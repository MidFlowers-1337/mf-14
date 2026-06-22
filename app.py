import os
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.config['SECRET_KEY'] = 'community_repair_system_2024'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///repair_system.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    name = db.Column(db.String(50), nullable=False)
    phone = db.Column(db.String(20))
    created_at = db.Column(db.DateTime, default=datetime.now)


class Technician(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    skills = db.Column(db.String(500), nullable=False)
    status = db.Column(db.String(20), default='available')
    user = db.relationship('User', backref='technician')


class WorkOrder(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_no = db.Column(db.String(30), unique=True, nullable=False)
    building = db.Column(db.String(20), nullable=False)
    room_number = db.Column(db.String(20), nullable=False)
    contact_name = db.Column(db.String(50), nullable=False)
    contact_phone = db.Column(db.String(20), nullable=False)
    repair_type = db.Column(db.String(50), nullable=False)
    urgency = db.Column(db.String(20), nullable=False)
    description = db.Column(db.Text, nullable=False)
    preferred_time = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(30), default='pending')
    assigned_to = db.Column(db.Integer, db.ForeignKey('user.id'))
    assigned_at = db.Column(db.DateTime)
    accepted_at = db.Column(db.DateTime)
    completed_at = db.Column(db.DateTime)
    completion_note = db.Column(db.Text)
    material_cost = db.Column(db.Float, default=0.0)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)
    needs_rework = db.Column(db.Boolean, default=False)
    technician = db.relationship('User', foreign_keys=[assigned_to], backref='assigned_orders')
    creator = db.relationship('User', foreign_keys=[created_by], backref='created_orders')
    visit_records = db.relationship('VisitRecord', backref='order', lazy=True, order_by='VisitRecord.created_at.desc()')


class VisitRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('work_order.id'), nullable=False)
    visited_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    is_satisfied = db.Column(db.Boolean, nullable=False)
    visit_remark = db.Column(db.Text)
    need_second_visit = db.Column(db.Boolean, default=False)
    second_visit_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.now)
    visitor = db.relationship('User', foreign_keys=[visited_by])


REPAIR_TYPES = ['水电维修', '家电维修', '门窗维修', '管道疏通', '墙面维修', '其他']
URGENCY_LEVELS = [('low', '低'), ('medium', '中'), ('high', '高'), ('urgent', '紧急')]
ORDER_STATUSES = [
    ('pending', '待分配'),
    ('assigned', '已派单'),
    ('accepted', '已接单'),
    ('in_progress', '处理中'),
    ('waiting_confirmation', '等待居民确认'),
    ('completed', '已完成'),
    ('cancelled', '已取消')
]

STATUS_TRANSITIONS = {
    'pending': ['assigned', 'cancelled'],
    'assigned': ['accepted', 'cancelled'],
    'accepted': ['in_progress', 'cancelled'],
    'in_progress': ['waiting_confirmation', 'cancelled'],
    'waiting_confirmation': ['completed', 'in_progress'],
    'completed': [],
    'cancelled': []
}
ROLES = [
    ('receptionist', '前台'),
    ('supervisor', '主管'),
    ('technician', '维修师傅')
]


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('请先登录', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


def role_required(roles):
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_role' not in session or session['user_role'] not in roles:
                flash('权限不足', 'error')
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def generate_order_no():
    now = datetime.now()
    prefix = now.strftime('WO%Y%m%d')
    last_order = WorkOrder.query.filter(WorkOrder.order_no.like(prefix + '%')).order_by(WorkOrder.order_no.desc()).first()
    if last_order:
        seq = int(last_order.order_no[-4:]) + 1
    else:
        seq = 1
    return f'{prefix}{seq:04d}'


def get_technician_today_tasks(technician_id, date=None):
    if date is None:
        date = datetime.now().date()
    start_of_day = datetime.combine(date, datetime.min.time())
    end_of_day = datetime.combine(date, datetime.max.time())
    return WorkOrder.query.filter(
        WorkOrder.assigned_to == technician_id,
        WorkOrder.preferred_time >= start_of_day,
        WorkOrder.preferred_time <= end_of_day,
        WorkOrder.status != 'cancelled'
    ).count()


def check_time_conflict(technician_id, preferred_time, exclude_order_id=None):
    time_window_start = preferred_time - timedelta(hours=1)
    time_window_end = preferred_time + timedelta(hours=1)
    query = WorkOrder.query.filter(
        WorkOrder.assigned_to == technician_id,
        WorkOrder.preferred_time >= time_window_start,
        WorkOrder.preferred_time <= time_window_end,
        WorkOrder.status != 'cancelled'
    )
    if exclude_order_id:
        query = query.filter(WorkOrder.id != exclude_order_id)
    conflicts = query.all()
    return conflicts


def can_transition_status(current_status, new_status):
    allowed = STATUS_TRANSITIONS.get(current_status, [])
    return new_status in allowed


def get_status_label(status):
    status_map = dict(ORDER_STATUSES)
    return status_map.get(status, status)


@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        if not username or not password:
            flash('请输入用户名和密码', 'error')
            return render_template('login.html')
        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            session['user_id'] = user.id
            session['username'] = user.username
            session['user_name'] = user.name
            session['user_role'] = user.role
            flash(f'欢迎回来，{user.name}！', 'success')
            return redirect(url_for('dashboard'))
        else:
            flash('用户名或密码错误', 'error')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('已退出登录', 'info')
    return redirect(url_for('login'))


@app.route('/switch_role')
@login_required
def switch_role():
    user_id = session.get('user_id')
    user = User.query.get(user_id)
    available_roles = [user.role]
    return render_template('switch_role.html', user=user, available_roles=available_roles)


@app.route('/dashboard')
@login_required
def dashboard():
    role = session.get('user_role')
    if role == 'receptionist':
        return redirect(url_for('create_order'))
    elif role == 'supervisor':
        return redirect(url_for('pending_orders'))
    elif role == 'technician':
        return redirect(url_for('technician_workbench'))
    return redirect(url_for('statistics'))


@app.route('/orders/create', methods=['GET', 'POST'])
@login_required
@role_required(['receptionist', 'supervisor'])
def create_order():
    if request.method == 'POST':
        try:
            building = request.form.get('building', '').strip()
            room_number = request.form.get('room_number', '').strip()
            contact_name = request.form.get('contact_name', '').strip()
            contact_phone = request.form.get('contact_phone', '').strip()
            repair_type = request.form.get('repair_type', '').strip()
            urgency = request.form.get('urgency', '').strip()
            description = request.form.get('description', '').strip()
            preferred_time_str = request.form.get('preferred_time', '').strip()
            if not all([building, room_number, contact_name, contact_phone, repair_type, urgency, description, preferred_time_str]):
                flash('请填写所有必填项', 'error')
                return render_template('create_order.html', repair_types=REPAIR_TYPES, urgency_levels=URGENCY_LEVELS)
            preferred_time = datetime.strptime(preferred_time_str, '%Y-%m-%dT%H:%M')
            if preferred_time < datetime.now():
                flash('希望上门时间不能早于当前时间', 'error')
                return render_template('create_order.html', repair_types=REPAIR_TYPES, urgency_levels=URGENCY_LEVELS)
            order = WorkOrder(
                order_no=generate_order_no(),
                building=building,
                room_number=room_number,
                contact_name=contact_name,
                contact_phone=contact_phone,
                repair_type=repair_type,
                urgency=urgency,
                description=description,
                preferred_time=preferred_time,
                created_by=session['user_id']
            )
            db.session.add(order)
            db.session.commit()
            flash(f'工单创建成功！工单号：{order.order_no}', 'success')
            return redirect(url_for('order_detail', order_id=order.id))
        except Exception as e:
            db.session.rollback()
            flash(f'创建工单失败：{str(e)}', 'error')
    return render_template('create_order.html', repair_types=REPAIR_TYPES, urgency_levels=URGENCY_LEVELS)


@app.route('/orders')
@login_required
def orders():
    page = request.args.get('page', 1, type=int)
    per_page = 10
    search = request.args.get('search', '').strip()
    status_filter = request.args.get('status', '').strip()
    urgency_filter = request.args.get('urgency', '').strip()
    repair_type_filter = request.args.get('repair_type', '').strip()
    needs_rework_filter = request.args.get('needs_rework', '').strip()
    query = WorkOrder.query
    if search:
        query = query.filter(
            db.or_(
                WorkOrder.order_no.contains(search),
                WorkOrder.building.contains(search),
                WorkOrder.room_number.contains(search),
                WorkOrder.contact_name.contains(search),
                WorkOrder.contact_phone.contains(search)
            )
        )
    if status_filter:
        query = query.filter(WorkOrder.status == status_filter)
    if urgency_filter:
        query = query.filter(WorkOrder.urgency == urgency_filter)
    if repair_type_filter:
        query = query.filter(WorkOrder.repair_type == repair_type_filter)
    if needs_rework_filter == 'yes':
        query = query.filter(WorkOrder.needs_rework == True)
    orders = query.order_by(WorkOrder.created_at.desc()).paginate(page=page, per_page=per_page, error_out=False)
    return render_template('orders.html', orders=orders, search=search, status_filter=status_filter,
                           urgency_filter=urgency_filter, repair_type_filter=repair_type_filter,
                           needs_rework_filter=needs_rework_filter,
                           order_statuses=ORDER_STATUSES, urgency_levels=URGENCY_LEVELS, repair_types=REPAIR_TYPES)


@app.route('/orders/<int:order_id>')
@login_required
def order_detail(order_id):
    order = WorkOrder.query.get_or_404(order_id)
    user_role = session.get('user_role')
    user_id = session.get('user_id')
    if user_role == 'technician' and order.assigned_to != user_id:
        flash('您无权查看该工单详情', 'error')
        return redirect(url_for('technician_workbench'))
    technicians = []
    if order.status == 'pending' and user_role in ['supervisor']:
        techs = Technician.query.all()
        for tech in techs:
            today_tasks = get_technician_today_tasks(tech.user_id)
            conflicts = check_time_conflict(tech.user_id, order.preferred_time)
            technicians.append({
                'technician': tech,
                'today_tasks': today_tasks,
                'conflicts': conflicts
            })
    return render_template('order_detail.html', order=order, technicians=technicians,
                           status_transitions=STATUS_TRANSITIONS)


@app.route('/orders/pending')
@login_required
@role_required(['supervisor'])
def pending_orders():
    pending_orders = WorkOrder.query.filter_by(status='pending').order_by(
        db.case(
            (WorkOrder.urgency == 'urgent', 1),
            (WorkOrder.urgency == 'high', 2),
            (WorkOrder.urgency == 'medium', 3),
            (WorkOrder.urgency == 'low', 4),
        ),
        WorkOrder.created_at.asc()
    ).all()
    return render_template('pending_orders.html', orders=pending_orders)


@app.route('/orders/<int:order_id>/assign', methods=['POST'])
@login_required
@role_required(['supervisor'])
def assign_order(order_id):
    order = WorkOrder.query.get_or_404(order_id)
    if order.status != 'pending':
        flash('该工单状态不允许派单', 'error')
        return redirect(url_for('order_detail', order_id=order_id))
    technician_id = request.form.get('technician_id', type=int)
    if not technician_id:
        flash('请选择维修师傅', 'error')
        return redirect(url_for('order_detail', order_id=order_id))
    technician = Technician.query.filter_by(user_id=technician_id).first()
    if not technician:
        flash('维修师傅不存在', 'error')
        return redirect(url_for('order_detail', order_id=order_id))
    conflicts = check_time_conflict(technician_id, order.preferred_time)
    if conflicts:
        flash(f'警告：该师傅在所选时间附近已有{len(conflicts)}个任务，存在时间冲突！', 'warning')
    try:
        order.assigned_to = technician_id
        order.status = 'assigned'
        order.assigned_at = datetime.now()
        db.session.commit()
        flash(f'工单已成功派单给{technician.user.name}', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'派单失败：{str(e)}', 'error')
    return redirect(url_for('order_detail', order_id=order_id))


@app.route('/technician/workbench')
@login_required
@role_required(['technician'])
def technician_workbench():
    user_id = session.get('user_id')
    today = datetime.now().date()
    start_of_day = datetime.combine(today, datetime.min.time())
    end_of_day = datetime.combine(today, datetime.max.time())
    today_orders = WorkOrder.query.filter(
        WorkOrder.assigned_to == user_id,
        WorkOrder.preferred_time >= start_of_day,
        WorkOrder.preferred_time <= end_of_day,
        WorkOrder.status != 'cancelled'
    ).order_by(WorkOrder.preferred_time.asc()).all()
    pending_orders = WorkOrder.query.filter(
        WorkOrder.assigned_to == user_id,
        WorkOrder.status.in_(['assigned', 'accepted', 'in_progress', 'waiting_confirmation'])
    ).order_by(WorkOrder.preferred_time.asc()).all()
    return render_template('technician_workbench.html', today_orders=today_orders, pending_orders=pending_orders,
                           order_statuses=ORDER_STATUSES)


@app.route('/orders/<int:order_id>/status', methods=['POST'])
@login_required
def update_order_status(order_id):
    order = WorkOrder.query.get_or_404(order_id)
    new_status = request.form.get('status', '').strip()
    completion_note = request.form.get('completion_note', '').strip()
    material_cost_str = request.form.get('material_cost', '0').strip()
    user_role = session.get('user_role')
    user_id = session.get('user_id')
    valid_statuses = [s[0] for s in ORDER_STATUSES]
    if new_status not in valid_statuses:
        flash('无效的状态', 'error')
        return redirect(url_for('order_detail', order_id=order_id))
    if user_role == 'technician' and order.assigned_to != user_id:
        flash('您只能更新分配给自己的工单', 'error')
        return redirect(url_for('order_detail', order_id=order_id))
    if not can_transition_status(order.status, new_status):
        flash(f'状态更新不允许：无法从「{get_status_label(order.status)}」变更为「{get_status_label(new_status)}」', 'error')
        return redirect(url_for('order_detail', order_id=order_id))
    if user_role == 'technician':
        allowed_tech_statuses = ['accepted', 'in_progress', 'waiting_confirmation', 'completed']
        if new_status not in allowed_tech_statuses:
            flash('维修师傅无权执行此操作', 'error')
            return redirect(url_for('order_detail', order_id=order_id))
    try:
        material_cost = 0.0
        if material_cost_str:
            try:
                material_cost = float(material_cost_str)
                if material_cost < 0:
                    material_cost = 0.0
            except ValueError:
                material_cost = 0.0
        order.status = new_status
        if new_status == 'accepted':
            order.accepted_at = datetime.now()
        if new_status == 'waiting_confirmation':
            if material_cost > 0:
                order.material_cost = material_cost
        if new_status == 'completed':
            order.completed_at = datetime.now()
            order.completion_note = completion_note
            if material_cost > 0:
                order.material_cost = material_cost
        db.session.commit()
        flash(f'工单状态已更新为「{get_status_label(new_status)}」', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'更新失败：{str(e)}', 'error')
    return redirect(url_for('order_detail', order_id=order_id))


@app.route('/orders/<int:order_id>/visit', methods=['POST'])
@login_required
@role_required(['receptionist', 'supervisor'])
def add_visit_record(order_id):
    order = WorkOrder.query.get_or_404(order_id)
    if order.status != 'completed':
        flash('只有已完成的工单才能进行回访', 'error')
        return redirect(url_for('order_detail', order_id=order_id))
    try:
        is_satisfied_str = request.form.get('is_satisfied', '').strip()
        visit_remark = request.form.get('visit_remark', '').strip()
        need_second_visit_str = request.form.get('need_second_visit', '').strip()
        second_visit_reason = request.form.get('second_visit_reason', '').strip()
        if is_satisfied_str not in ['yes', 'no']:
            flash('请选择居民是否满意', 'error')
            return redirect(url_for('order_detail', order_id=order_id))
        is_satisfied = is_satisfied_str == 'yes'
        need_second_visit = need_second_visit_str == 'yes'
        if need_second_visit and not second_visit_reason:
            flash('请填写二次上门原因', 'error')
            return redirect(url_for('order_detail', order_id=order_id))
        visit_record = VisitRecord(
            order_id=order_id,
            visited_by=session['user_id'],
            is_satisfied=is_satisfied,
            visit_remark=visit_remark,
            need_second_visit=need_second_visit,
            second_visit_reason=second_visit_reason if need_second_visit else None
        )
        db.session.add(visit_record)
        if need_second_visit:
            order.needs_rework = True
        db.session.commit()
        flash('回访记录已保存', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'保存回访记录失败：{str(e)}', 'error')
    return redirect(url_for('order_detail', order_id=order_id))


@app.route('/statistics')
@login_required
def statistics():
    total_orders = WorkOrder.query.count()
    status_counts = {}
    for status, _ in ORDER_STATUSES:
        count = WorkOrder.query.filter_by(status=status).count()
        status_counts[status] = count
    urgent_count = WorkOrder.query.filter(WorkOrder.urgency.in_(['urgent', 'high'])).count()
    today = datetime.now().date()
    start_of_day = datetime.combine(today, datetime.min.time())
    end_of_day = datetime.combine(today, datetime.max.time())
    technicians = Technician.query.all()
    tech_today_tasks = []
    for tech in technicians:
        task_count = get_technician_today_tasks(tech.user_id, today)
        tech_today_tasks.append({
            'name': tech.user.name,
            'skills': tech.skills,
            'task_count': task_count
        })
    completed_orders = WorkOrder.query.filter(
        WorkOrder.status == 'completed',
        WorkOrder.completed_at.isnot(None),
        WorkOrder.assigned_at.isnot(None)
    ).all()
    if completed_orders:
        total_time = timedelta()
        valid_count = 0
        for order in completed_orders:
            if order.completed_at and order.assigned_at:
                time_diff = order.completed_at - order.assigned_at
                if time_diff.total_seconds() > 0:
                    total_time += time_diff
                    valid_count += 1
        if valid_count > 0:
            avg_seconds = total_time.total_seconds() / valid_count
            avg_hours = avg_seconds / 3600
            average_completion_time = f'{avg_hours:.1f} 小时'
        else:
            average_completion_time = '暂无数据'
    else:
        average_completion_time = '暂无数据'
    weekly_data = []
    for i in range(6, -1, -1):
        day = today - timedelta(days=i)
        day_start = datetime.combine(day, datetime.min.time())
        day_end = datetime.combine(day, datetime.max.time())
        created_count = WorkOrder.query.filter(
            WorkOrder.created_at >= day_start,
            WorkOrder.created_at <= day_end
        ).count()
        completed_count = WorkOrder.query.filter(
            WorkOrder.completed_at >= day_start,
            WorkOrder.completed_at <= day_end
        ).count()
        weekly_data.append({
            'date': day.strftime('%m-%d'),
            'created': created_count,
            'completed': completed_count
        })
    rework_count = WorkOrder.query.filter_by(needs_rework=True).count()
    visited_orders = WorkOrder.query.filter(WorkOrder.visit_records.any()).all()
    satisfied_count = 0
    dissatisfied_count = 0
    for order in visited_orders:
        latest_visit = order.visit_records[0] if order.visit_records else None
        if latest_visit:
            if latest_visit.is_satisfied:
                satisfied_count += 1
            else:
                dissatisfied_count += 1
    return render_template('statistics.html',
                           total_orders=total_orders,
                           status_counts=status_counts,
                           urgent_count=urgent_count,
                           tech_today_tasks=tech_today_tasks,
                           average_completion_time=average_completion_time,
                           weekly_data=weekly_data,
                           rework_count=rework_count,
                           satisfied_count=satisfied_count,
                           dissatisfied_count=dissatisfied_count,
                           order_statuses=ORDER_STATUSES)


@app.route('/api/technicians/<int:tech_id>/check_conflict')
@login_required
@role_required(['supervisor'])
def check_technician_conflict(tech_id):
    preferred_time_str = request.args.get('preferred_time', '')
    order_id = request.args.get('order_id', type=int)
    if not preferred_time_str:
        return jsonify({'error': '缺少时间参数'}), 400
    try:
        preferred_time = datetime.strptime(preferred_time_str, '%Y-%m-%dT%H:%M')
    except ValueError:
        return jsonify({'error': '时间格式错误'}), 400
    conflicts = check_time_conflict(tech_id, preferred_time, order_id)
    today_tasks = get_technician_today_tasks(tech_id, preferred_time.date())
    technician = Technician.query.filter_by(user_id=tech_id).first()
    return jsonify({
        'conflicts': [{
            'order_no': c.order_no,
            'time': c.preferred_time.strftime('%Y-%m-%d %H:%M'),
            'building': f'{c.building}栋{c.room_number}室'
        } for c in conflicts],
        'today_tasks': today_tasks,
        'skills': technician.skills if technician else ''
    })


def init_database():
    with app.app_context():
        db.create_all()
        try:
            from sqlalchemy import text
            inspector = db.inspect(db.engine)
            columns = [col['name'] for col in inspector.get_columns('work_order')]
            if 'needs_rework' not in columns:
                db.session.execute(text('ALTER TABLE work_order ADD COLUMN needs_rework BOOLEAN DEFAULT 0'))
                db.session.commit()
                print('已添加 needs_rework 字段到 work_order 表')
        except Exception as e:
            print(f'数据库迁移检查跳过：{str(e)}')
        if not User.query.first():
            users_data = [
                {'username': 'qiantai', 'password': '123456', 'role': 'receptionist', 'name': '张前台', 'phone': '13800138001'},
                {'username': 'zhuguan', 'password': '123456', 'role': 'supervisor', 'name': '李主管', 'phone': '13800138002'},
                {'username': 'shifu1', 'password': '123456', 'role': 'technician', 'name': '王水电', 'phone': '13800138003'},
                {'username': 'shifu2', 'password': '123456', 'role': 'technician', 'name': '赵维修', 'phone': '13800138004'},
                {'username': 'shifu3', 'password': '123456', 'role': 'technician', 'name': '刘万能', 'phone': '13800138005'},
            ]
            for user_data in users_data:
                user = User(
                    username=user_data['username'],
                    password=generate_password_hash(user_data['password']),
                    role=user_data['role'],
                    name=user_data['name'],
                    phone=user_data['phone']
                )
                db.session.add(user)
            db.session.commit()
            technicians_data = [
                {'user_id': 3, 'skills': '水电维修,管道疏通,家电维修'},
                {'user_id': 4, 'skills': '门窗维修,墙面维修,水电维修'},
                {'user_id': 5, 'skills': '水电维修,家电维修,门窗维修,管道疏通,墙面维修,其他'},
            ]
            for tech_data in technicians_data:
                tech = Technician(user_id=tech_data['user_id'], skills=tech_data['skills'])
                db.session.add(tech)
            db.session.commit()
            print('数据库初始化完成！')
            print('默认账号：')
            print('  前台：qiantai / 123456')
            print('  主管：zhuguan / 123456')
            print('  维修师傅1：shifu1 / 123456 (技能：水电维修,管道疏通,家电维修)')
            print('  维修师傅2：shifu2 / 123456 (技能：门窗维修,墙面维修,水电维修)')
            print('  维修师傅3：shifu3 / 123456 (技能：全能)')
        else:
            print('数据库已存在，跳过初始化')


if __name__ == '__main__':
    init_database()
    app.run(debug=True, host='0.0.0.0', port=5000)
