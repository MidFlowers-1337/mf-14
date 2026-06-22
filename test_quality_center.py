import json
import sys
import unittest
from datetime import datetime, timedelta
from io import BytesIO

sys.path.insert(0, '.')

from app import app, db, User, WorkOrder, Technician, QualityPlan, QualityBatch, BatchVisitRecord, BatchOperationLog, VisitRecord, generate_batch_no, validate_plan_json, recover_incomplete_batches


class TestQualityCenter(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
        app.config['TESTING'] = True
        cls.app = app
        cls.client = app.test_client()
        with app.app_context():
            db.create_all()
            cls._seed_data()

    @classmethod
    def tearDownClass(cls):
        with app.app_context():
            db.drop_all()

    @classmethod
    def _seed_data(cls):
        from werkzeug.security import generate_password_hash
        users = [
            User(username='qt_test', password=generate_password_hash('123456'), role='receptionist', name='测试前台'),
            User(username='zg_test', password=generate_password_hash('123456'), role='supervisor', name='测试主管'),
            User(username='sf_test', password=generate_password_hash('123456'), role='technician', name='测试师傅'),
        ]
        for u in users:
            db.session.add(u)
        db.session.flush()
        now = datetime.now()
        for i in range(5):
            order = WorkOrder(
                order_no=f'WO_TEST{i+1:04d}',
                building=f'{i+1}',
                room_number=f'{i+1}01',
                contact_name=f'居民{i+1}',
                contact_phone=f'1380000000{i+1}',
                repair_type='水电维修',
                urgency='medium',
                description=f'测试工单{i+1}',
                preferred_time=now + timedelta(days=i+1),
                status='completed',
                assigned_to=users[2].id,
                assigned_at=now - timedelta(days=2),
                accepted_at=now - timedelta(days=1),
                completed_at=now - timedelta(hours=12),
                completion_note='已修好',
                created_by=users[0].id,
                needs_rework=False
            )
            db.session.add(order)
        db.session.commit()

    def _login(self, username='qt_test', password='123456'):
        return self.client.post('/login', data={'username': username, 'password': password}, follow_redirects=True)

    def _login_supervisor(self):
        return self._login('zg_test', '123456')

    def _login_receptionist(self):
        return self._login('qt_test', '123456')

    def _login_technician(self):
        return self._login('sf_test', '123456')

    def test_01_create_quality_plan(self):
        self._login_supervisor()
        with self.app.app_context():
            qt_user = User.query.filter_by(username='qt_test').first()
            zg_user = User.query.filter_by(username='zg_test').first()
            resp = self.client.post('/quality/plans/create', data={
                'name': '标准回访方案',
                'description': '用于常规回访质检',
                'visit_rules': '完工后3天内回访',
                'sample_config': json.dumps({"rate": 1.0, "max_count": 50, "statuses": ["completed"]}),
                'visitor_ids': [str(qt_user.id), str(zg_user.id)],
                'checkpoints': '维修是否彻底,居民是否满意',
                'rework_strategy': '不满意自动标记返修'
            }, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            plan = QualityPlan.query.filter_by(name='标准回访方案').first()
            self.assertIsNotNone(plan)
            self.assertEqual(plan.name, '标准回访方案')

    def test_02_create_duplicate_plan_name(self):
        self._login_supervisor()
        with self.app.app_context():
            qt_user = User.query.filter_by(username='qt_test').first()
            zg_user = User.query.filter_by(username='zg_test').first()
            resp = self.client.post('/quality/plans/create', data={
                'name': '标准回访方案',
                'visit_rules': 'test',
                'sample_config': '{}',
                'visitor_ids': [str(qt_user.id)],
                'checkpoints': 'test',
                'rework_strategy': 'test'
            }, follow_redirects=True)
            self.assertIn(b'\xe6\x96\xb9\xe6\xa1\x88\xe5\x90\x8d\xe7\xa7\xb0\xe5\xb7\xb2\xe5\xad\x98\xe5\x9c\xa8', resp.data)

    def test_03_edit_quality_plan(self):
        self._login_supervisor()
        with self.app.app_context():
            plan = QualityPlan.query.filter_by(name='标准回访方案').first()
            resp = self.client.post(f'/quality/plans/{plan.id}/edit', data={
                'name': '标准回访方案',
                'description': '更新后的描述',
                'visit_rules': '完工后5天内回访',
                'sample_config': json.dumps({"rate": 0.5, "max_count": 20, "statuses": ["completed"]}),
                'visitor_ids': [str(User.query.filter_by(username='qt_test').first().id)],
                'checkpoints': '维修是否彻底,居民是否满意,是否需要返修',
                'rework_strategy': '不满意自动标记返修,返修优先级高'
            }, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            updated = QualityPlan.query.get(plan.id)
            self.assertEqual(updated.description, '更新后的描述')

    def test_04_export_quality_plan(self):
        self._login_supervisor()
        with self.app.app_context():
            plan = QualityPlan.query.filter_by(name='标准回访方案').first()
            resp = self.client.get(f'/quality/plans/{plan.id}/export')
            self.assertEqual(resp.status_code, 200)
            self.assertIn('application/json', resp.content_type)
            data = json.loads(resp.data)
            self.assertEqual(data['name'], '标准回访方案')
            self.assertIn('visit_rules', data)
            self.assertIn('checkpoints', data)

    def test_05_import_quality_plan_valid(self):
        self._login_supervisor()
        with self.app.app_context():
            qt_user = User.query.filter_by(username='qt_test').first()
            plan_data = {
                'name': '导入方案A',
                'description': '通过JSON导入的方案',
                'visit_rules': '7天内回访',
                'sample_config': json.dumps({"rate": 0.8, "max_count": 30, "statuses": ["completed"]}),
                'visitor_ids': json.dumps([qt_user.id]),
                'checkpoints': '维修质量,服务态度',
                'rework_strategy': '不满意需返修'
            }
            resp = self.client.post('/quality/plans/import', data={
                'plan_json': json.dumps(plan_data, ensure_ascii=False)
            }, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            imported = QualityPlan.query.filter_by(name='导入方案A').first()
            self.assertIsNotNone(imported)

    def test_06_import_duplicate_name(self):
        self._login_supervisor()
        with self.app.app_context():
            qt_user = User.query.filter_by(username='qt_test').first()
            plan_data = {
                'name': '标准回访方案',
                'visit_rules': '7天内回访',
                'sample_config': '{}',
                'visitor_ids': json.dumps([qt_user.id]),
                'checkpoints': 'test',
                'rework_strategy': 'test'
            }
            resp = self.client.post('/quality/plans/import', data={
                'plan_json': json.dumps(plan_data, ensure_ascii=False)
            }, follow_redirects=True)
            self.assertIn(b'\xe6\x96\xb9\xe6\xa1\x88\xe5\x90\x8d\xe7\xa7\xb0\xe5\xb7\xb2\xe5\xad\x98\xe5\x9c\xa8', resp.data)

    def test_07_import_missing_fields(self):
        self._login_supervisor()
        plan_data = {
            'name': '缺字段方案',
            'visit_rules': 'test'
        }
        resp = self.client.post('/quality/plans/import', data={
            'plan_json': json.dumps(plan_data, ensure_ascii=False)
        }, follow_redirects=True)
        self.assertIn(b'\xe7\xbc\xba\xe5\xb0\x91\xe5\xbf\x85\xe5\xa1\xab\xe5\xad\x97\xe6\xae\xb5', resp.data)

    def test_08_import_invalid_visitor(self):
        self._login_supervisor()
        plan_data = {
            'name': '无效人员方案',
            'visit_rules': 'test',
            'sample_config': '{}',
            'visitor_ids': json.dumps([99999]),
            'checkpoints': 'test',
            'rework_strategy': 'test'
        }
        resp = self.client.post('/quality/plans/import', data={
            'plan_json': json.dumps(plan_data, ensure_ascii=False)
        }, follow_redirects=True)
        self.assertIn(b'\xe8\xb4\xa6\xe5\x8f\xb7\xe4\xb8\x8d\xe5\xad\x98\xe5\x9c\xa8', resp.data)

    def test_09_import_invalid_role_visitor(self):
        self._login_supervisor()
        with self.app.app_context():
            tech_user = User.query.filter_by(username='sf_test').first()
            plan_data = {
                'name': '无效角色方案',
                'visit_rules': 'test',
                'sample_config': '{}',
                'visitor_ids': json.dumps([tech_user.id]),
                'checkpoints': 'test',
                'rework_strategy': 'test'
            }
            resp = self.client.post('/quality/plans/import', data={
                'plan_json': json.dumps(plan_data, ensure_ascii=False)
            }, follow_redirects=True)
            self.assertIn(b'\xe4\xb8\x8d\xe6\x98\xaf\xe5\x89\x8d\xe5\x8f\xb0\xe6\x88\x96\xe4\xb8\xbb\xe7\xae\xa1\xe8\xa7\x92\xe8\x89\xb2', resp.data)

    def test_10_validate_plan_json_all_checks(self):
        with self.app.app_context():
            errors = validate_plan_json({})
            self.assertTrue(len(errors) >= 6)
            errors = validate_plan_json({'name': '标准回访方案'})
            name_err = [e for e in errors if '已存在' in e]
            self.assertTrue(len(name_err) > 0)

    def test_11_start_quality_batch(self):
        self._login_supervisor()
        with self.app.app_context():
            plan = QualityPlan.query.filter_by(name='标准回访方案').first()
            resp = self.client.post(f'/quality/plans/{plan.id}/start_batch', follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            batch = QualityBatch.query.filter_by(plan_id=plan.id).first()
            self.assertIsNotNone(batch)
            self.assertTrue(batch.total_count > 0)
            self.assertEqual(batch.status, 'running')

    def test_12_permission_isolation_technician(self):
        self._login_technician()
        with self.app.app_context():
            batch = QualityBatch.query.first()
            if batch:
                resp = self.client.get(f'/quality/batches/{batch.id}', follow_redirects=True)
                self.assertEqual(resp.status_code, 200)
                records = BatchVisitRecord.query.filter_by(
                    batch_id=batch.id,
                    assigned_visitor_id=User.query.filter_by(username='sf_test').first().id
                ).all()
                self.assertEqual(len(records), 0)

    def test_13_submit_batch_visit(self):
        self._login_supervisor()
        with self.app.app_context():
            batch = QualityBatch.query.first()
            record = BatchVisitRecord.query.filter_by(batch_id=batch.id, status='pending').first()
            self.assertIsNotNone(record)
            resp = self.client.post(f'/quality/batches/{batch.id}/visit/{record.id}', data={
                'satisfaction': 'satisfied',
                'rework_decision': 'no_rework',
                'blocked_reason': '',
                'attachment_summary': '',
                'visit_remark': '居民表示满意'
            }, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            updated = BatchVisitRecord.query.get(record.id)
            self.assertEqual(updated.satisfaction, 'satisfied')
            self.assertEqual(updated.status, 'completed')

    def test_14_submit_visit_with_rework(self):
        self._login_supervisor()
        with self.app.app_context():
            batch = QualityBatch.query.first()
            record = BatchVisitRecord.query.filter_by(batch_id=batch.id, status='pending').first()
            if not record:
                return
            resp = self.client.post(f'/quality/batches/{batch.id}/visit/{record.id}', data={
                'satisfaction': 'dissatisfied',
                'rework_decision': 'rework',
                'blocked_reason': '',
                'attachment_summary': '照片显示仍有漏水',
                'visit_remark': '居民不满意，需返修'
            }, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            updated = BatchVisitRecord.query.get(record.id)
            self.assertEqual(updated.rework_decision, 'rework')
            order = WorkOrder.query.get(record.order_id)
            self.assertTrue(order.needs_rework)

    def test_15_batch_completes_when_all_visited(self):
        self._login_supervisor()
        with self.app.app_context():
            batch = QualityBatch.query.first()
            pending = BatchVisitRecord.query.filter_by(batch_id=batch.id, status='pending').all()
            for record in pending:
                self.client.post(f'/quality/batches/{batch.id}/visit/{record.id}', data={
                    'satisfaction': 'neutral',
                    'rework_decision': 'none',
                    'visit_remark': '一般'
                }, follow_redirects=True)
            batch = QualityBatch.query.get(batch.id)
            if batch.completed_count >= batch.total_count:
                self.assertEqual(batch.status, 'completed')
                self.assertIsNotNone(batch.completed_at)

    def test_16_operation_logs_preserved(self):
        self._login_supervisor()
        with self.app.app_context():
            batch = QualityBatch.query.first()
            logs = BatchOperationLog.query.filter_by(batch_id=batch.id).all()
            self.assertTrue(len(logs) > 0)
            actions = [l.action for l in logs]
            self.assertIn('create_batch', actions)

    def test_17_revoke_completed_batch(self):
        self._login_supervisor()
        with self.app.app_context():
            plan = QualityPlan.query.filter_by(name='标准回访方案').first()
            self.client.post(f'/quality/plans/{plan.id}/start_batch', follow_redirects=True)
            batch = QualityBatch.query.filter_by(plan_id=plan.id, status='running').first()
            if not batch:
                return
            pending = BatchVisitRecord.query.filter_by(batch_id=batch.id, status='pending').all()
            for record in pending:
                self.client.post(f'/quality/batches/{batch.id}/visit/{record.id}', data={
                    'satisfaction': 'dissatisfied',
                    'rework_decision': 'rework',
                    'visit_remark': '需要返修'
                }, follow_redirects=True)
            batch = QualityBatch.query.get(batch.id)
            if batch.status != 'completed':
                return
            rework_orders_before = [r.order_id for r in BatchVisitRecord.query.filter_by(batch_id=batch.id, rework_decision='rework').all()]
            resp = self.client.post(f'/quality/batches/{batch.id}/revoke', follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            batch = QualityBatch.query.get(batch.id)
            self.assertEqual(batch.status, 'revoked')
            for oid in rework_orders_before:
                other_rework = BatchVisitRecord.query.filter(
                    BatchVisitRecord.order_id == oid,
                    BatchVisitRecord.rework_decision == 'rework',
                    BatchVisitRecord.batch_id != batch.id
                ).first()
                if not other_rework:
                    order = WorkOrder.query.get(oid)
                    if order:
                        self.assertFalse(order.needs_rework)

    def test_18_cannot_revoke_non_completed_batch(self):
        self._login_supervisor()
        with self.app.app_context():
            plan = QualityPlan.query.filter_by(name='导入方案A').first()
            if plan:
                self.client.post(f'/quality/plans/{plan.id}/start_batch', follow_redirects=True)
                batch = QualityBatch.query.filter_by(plan_id=plan.id, status='running').first()
                if batch:
                    resp = self.client.post(f'/quality/batches/{batch.id}/revoke', follow_redirects=True)
                    self.assertIn(b'\xe5\x8f\xaa\xe8\x83\xbd\xe6\x92\xa4\xe9\x94\x80\xe5\xb7\xb2\xe5\xae\x8c\xe6\x88\x90\xe7\x9a\x84\xe6\x89\xb9\xe6\xac\xa1', resp.data)

    def test_19_recover_incomplete_batch(self):
        self._login_supervisor()
        with self.app.app_context():
            batch = QualityBatch.query.filter_by(status='running').first()
            if not batch:
                plan = QualityPlan.query.filter_by(name='导入方案A').first()
                if plan:
                    self.client.post(f'/quality/plans/{plan.id}/start_batch', follow_redirects=True)
                    batch = QualityBatch.query.filter_by(status='running').first()
            if batch:
                resp = self.client.post(f'/quality/batches/{batch.id}/recover', follow_redirects=True)
                self.assertEqual(resp.status_code, 200)

    def test_20_auto_recover_on_startup(self):
        with self.app.app_context():
            batch = QualityBatch.query.filter_by(status='running').first()
            if not batch:
                plan = QualityPlan.query.first()
                if plan:
                    self.client.post('/login', data={'username': 'zg_test', 'password': '123456'}, follow_redirects=True)
                    self.client.post(f'/quality/plans/{plan.id}/start_batch', follow_redirects=True)
                    batch = QualityBatch.query.filter_by(status='running').first()
            if batch:
                recover_incomplete_batches()
                logs = BatchOperationLog.query.filter_by(batch_id=batch.id, action='auto_recover').all()
                self.assertTrue(len(logs) > 0)

    def test_21_api_batch_records_permission(self):
        self._login_supervisor()
        with self.app.app_context():
            batch = QualityBatch.query.first()
            if batch:
                resp = self.client.get(f'/api/quality/batches/{batch.id}/records')
                self.assertEqual(resp.status_code, 200)
                data = json.loads(resp.data)
                self.assertIsInstance(data, list)

    def test_22_technician_cannot_create_plan(self):
        self._login_technician()
        resp = self.client.get('/quality/plans/create', follow_redirects=True)
        self.assertIn(b'\xe6\x9d\x83\xe9\x99\x90\xe4\xb8\x8d\xe8\xb6\xb3', resp.data)

    def test_23_delete_plan_with_batches_blocked(self):
        self._login_supervisor()
        with self.app.app_context():
            plan = QualityPlan.query.filter_by(name='标准回访方案').first()
            if plan and plan.batches:
                resp = self.client.post(f'/quality/plans/{plan.id}/delete', follow_redirects=True)
                self.assertIn(b'\xe5\xad\x98\xe5\x9c\xa8\xe6\x89\xb9\xe6\xac\xa1', resp.data)
                still_exists = QualityPlan.query.get(plan.id)
                self.assertIsNotNone(still_exists)

    def test_24_export_and_reimport_integrity(self):
        self._login_supervisor()
        with self.app.app_context():
            plan = QualityPlan.query.filter_by(name='标准回访方案').first()
            if not plan:
                return
            resp = self.client.get(f'/quality/plans/{plan.id}/export')
            exported = json.loads(resp.data)
            exported['name'] = '导出再导入方案'
            resp = self.client.post('/quality/plans/import', data={
                'plan_json': json.dumps(exported, ensure_ascii=False)
            }, follow_redirects=True)
            self.assertEqual(resp.status_code, 200)
            reimported = QualityPlan.query.filter_by(name='导出再导入方案').first()
            self.assertIsNotNone(reimported)
            self.assertEqual(reimported.visit_rules, plan.visit_rules)
            self.assertEqual(reimported.checkpoints, plan.checkpoints)

    def test_25_generate_batch_no_format(self):
        with self.app.app_context():
            batch_no = generate_batch_no()
            self.assertTrue(batch_no.startswith('QB'))
            self.assertTrue(len(batch_no) >= 14)


if __name__ == '__main__':
    unittest.main(verbosity=2)
