import json
from datetime import time, timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone

from accounts.models import ApiCall, ApiKey
from tasks.models import List, Project, Section, Task

from .models import Jingle, Pager, PagerNotice, PairingRequest, QuietPeriod


class JingleTests(TestCase):
    def test_payloads(self):
        jingle = Jingle(name='Test', bpm=120, steps=[0, -1, -1, 7, 7] + [-1] * 11)
        self.assertEqual(jingle.step_ms, 125)
        self.assertEqual(jingle.notes(), [[1047, 125], [0, 250], [523, 125], [523, 125]])
        self.assertEqual(jingle.payload('active'), {'type': 'beeps', 'pattern': [125, -250, 125, 125]})
        self.assertEqual(Jingle(steps=['x', 99]).clean_steps(), [-1] * 16)
        self.assertEqual(Jingle.default().name, 'Bell Tower chime')


class PagerApiTests(TestCase):
    def setUp(self):
        self.planner = User.objects.create_user('dana', first_name='Dana', is_staff=True)
        self.bob = User.objects.create_user('bob', first_name='Bob')
        self.project = Project.objects.create(name='Fair')
        self.kitchen = List.objects.create(name='Kitchen', project=self.project)
        self.kitchen.add_member(self.bob)
        self.prep = Section.objects.create(list=self.kitchen, name='Prep')
        self.now = timezone.now()
        self.soon = Task.objects.create(title='Light the ovens', list=self.kitchen, due_at=self.now + timedelta(minutes=10))
        self.late = Task.objects.create(title='Order flour', list=self.kitchen, due_at=self.now - timedelta(hours=1), section=self.prep)
        self.loose = Task.objects.create(title='Wipe counters', list=self.kitchen, assignee=self.bob)
        Task.objects.create(title='Done already', list=self.kitchen, completed=True)
        self.pager = Pager.objects.create(name='Kitchen pager', follow='list', follow_list=self.kitchen,
                                          new_task_jingle=Jingle.default(), overdue_jingle=Jingle.default(), reminder_on=True)
        self.token = self.pager.issue_token()
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {self.token}'}

    def get(self, **params):
        return self.client.get('/api/pagers/kitchen/tasks', params, **self.auth).json()

    def test_slug_and_follow_text(self):
        self.assertEqual(self.pager.slug, 'kitchen')
        self.assertEqual(self.pager.follows_text, 'Fair › Kitchen')
        self.assertEqual(Pager.objects.create(name='Kitchen pager').slug, 'kitchen-2')

    def test_tasks_and_sounds_play_once(self):
        self.assertEqual(self.client.get('/api/pagers/kitchen/tasks').status_code, 401)
        self.assertEqual(self.client.get('/api/pagers/kitchen/tasks', HTTP_AUTHORIZATION='Bearer btp_wrong').status_code, 401)
        data = self.get(battery='92', firmware='0.3.1')
        self.assertEqual([t['title'] for t in data['tasks']], ['Order flour', 'Light the ovens', 'Wipe counters'])  # due first
        self.assertEqual((data['open'], data['pager']['title'], data['follows']), (3, 'KITCHEN', 'Fair › Kitchen'))
        events = sorted((s['event'], s['task']) for s in data['sounds'])
        self.assertEqual(events, sorted([
            ('new_task', self.late.pk), ('new_task', self.soon.pk), ('new_task', self.loose.pk),
            ('overdue', self.late.pk), ('reminder', self.soon.pk)]))
        self.assertEqual(data['sounds'][0]['jingle']['type'], 'tones')
        self.pager.refresh_from_db()
        self.assertTrue(self.pager.is_online)
        self.assertEqual((self.pager.battery, self.pager.firmware), (92, '0.3.1'))
        self.assertIsNotNone(Task.objects.get(pk=self.late.pk).paged_at)
        self.assertEqual(self.get()['sounds'], [])  # each sound once
        self.assertTrue(ApiCall.objects.filter(caller='Kitchen pager', path='/api/pagers/kitchen/tasks').exists())

        fresh = Task.objects.create(title='Unload the van', list=self.kitchen)
        self.assertEqual([(s['event'], s['task']) for s in self.get()['sounds']], [('new_task', fresh.pk)])

    def test_follow_section_and_person(self):
        self.pager.follow, self.pager.follow_section = 'section', self.prep
        self.pager.save()
        self.assertEqual([t['title'] for t in self.get()['tasks']], ['Order flour'])
        self.pager.follow, self.pager.follow_user, self.pager.follow_project = 'person', self.bob, self.project
        self.pager.save()
        self.assertEqual([t['title'] for t in self.get()['tasks']], ['Wipe counters'])
        self.assertEqual(self.pager.follows_text, "Bob's tasks · Fair")
        self.project.archive()
        self.assertEqual(self.get()['tasks'], [])

    def test_quiet_hours(self):
        local = timezone.localtime(self.now)
        QuietPeriod.objects.create(pager=self.pager, name='Now', start=time(0, 0), end=time(23, 59, 59), days=[local.weekday()])
        self.pager.quiet_on = True
        self.pager.save()
        data = self.get()
        self.assertTrue(data['quiet'])
        self.assertEqual(data['sounds'], [])
        self.pager.quiet_mode = 'overdue'
        self.pager.save()
        self.assertEqual([(s['event'], s['task']) for s in self.get()['sounds']], [('overdue', self.late.pk)])
        self.pager.quiet_on = False
        self.pager.save()
        self.assertEqual(len(self.get()['sounds']), 4)  # the ones that waited

        overnight = QuietPeriod(start=time(22), end=time(7), days=[6, 0, 1, 2, 3])
        self.assertEqual(overnight.summary, 'Quiet from 10:00 PM until 7:00 AM the next morning, Sunday to Thursday nights.')
        friday_morning = local.replace(hour=6) + timedelta(days=(4 - local.weekday()) % 7)
        self.assertTrue(overnight.covers(friday_morning))  # the tail of Thursday night
        self.assertFalse(overnight.covers(friday_morning.replace(hour=23)))

    def test_ack_and_check_off(self):
        url = '/api/pagers/kitchen/ack'
        body = json.dumps({'task': self.late.pk, 'done': True})
        self.assertEqual(self.client.post(url, body, content_type='application/json').status_code, 401)
        resp = self.client.post(url, body, content_type='application/json', **self.auth).json()
        self.assertEqual(resp, {'acknowledged': self.late.pk, 'done': False})  # checking off isn't switched on
        self.pager.refresh_from_db()
        self.assertEqual(self.pager.last_ack_title, 'Order flour')
        self.pager.allow_check_off = True
        self.pager.save()
        self.client.post(url, body, content_type='application/json', **self.auth)
        self.assertTrue(Task.objects.get(pk=self.late.pk).completed)
        self.assertEqual(self.client.post(url, body, content_type='application/json', **self.auth).status_code, 404)

    def test_readers(self):
        _, secret = ApiKey.issue(self.planner, 'Kitchen display')
        resp = self.client.get('/api/pagers/kitchen/tasks/', HTTP_AUTHORIZATION=f'Bearer {secret}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['sounds'], [])
        self.assertFalse(PagerNotice.objects.exists())  # reading doesn't use up the pager's sounds
        _, secret = ApiKey.issue(self.bob, 'Nosy')
        self.assertEqual(self.client.get('/api/pagers/kitchen/tasks', HTTP_AUTHORIZATION=f'Bearer {secret}').status_code, 401)

    def test_send_to_pager_buzzes_again(self):
        self.get()
        self.client.force_login(self.planner)
        self.client.post(f'/tasks/{self.loose.pk}/page/')
        self.client.logout()
        self.assertEqual([(s['event'], s['task']) for s in self.get()['sounds']], [('new_task', self.loose.pk)])
        resp = self.client.post(f'/api/tasks/{self.late.pk}/page/', HTTP_AUTHORIZATION=f'Bearer {ApiKey.issue(self.planner, "x")[1]}')
        self.assertEqual(resp.json()['sent_to'], ['Kitchen pager'])


class PagerPagesTests(TestCase):
    def setUp(self):
        self.planner = User.objects.create_user('dana', is_staff=True)
        self.client.force_login(self.planner)
        self.kitchen = List.objects.create(name='Kitchen')
        Task.objects.create(title='Order flour', list=self.kitchen)

    def test_pairing(self):
        start = self.client.post('/api/pagers/pair', json.dumps({'model': 'ESP32 · 1.9 in screen', 'buzzer': 'active'}),
                                 content_type='application/json').json()
        claim = lambda: self.client.post('/api/pagers/pair/claim', json.dumps({'device_secret': start['device_secret']}),  # noqa: E731
                                         content_type='application/json')
        self.assertEqual(claim().status_code, 202)
        resp = self.client.post('/pagers/pair/', {'code': '000000' if start['code'] != '000000' else '111111'}, follow=True)
        self.assertContains(resp, 'showing on any pager right now')
        resp = self.client.post('/pagers/pair/', {'code': start['code']})
        pager = Pager.objects.get()
        self.assertRedirects(resp, f'/pagers/{pager.slug}/')
        self.assertEqual((pager.buzzer, pager.new_task_jingle), ('active', Jingle.default()))
        paired = claim().json()
        self.assertEqual((paired['status'], paired['slug']), ('paired', pager.slug))
        self.assertEqual(self.client.get(paired['tasks_url'], HTTP_AUTHORIZATION=f'Bearer {paired["token"]}').status_code, 200)
        self.assertEqual(claim().status_code, 404)  # the key is handed over once
        self.assertFalse(PairingRequest.objects.exists())

    def test_settings_page(self):
        resp = self.client.post('/pagers/add/', {'name': 'Kitchen pager'}, follow=True)
        self.assertContains(resp, 'btp_')
        pager = Pager.objects.get()
        self.assertContains(self.client.get('/pagers/'), 'Screen is blank')
        jingle = Jingle.objects.last()
        self.client.post(f'/pagers/{pager.slug}/', {
            'name': 'Kitchen pager', 'follow': 'list', 'follow_list': self.kitchen.pk, 'order': 'new', 'per_screen': '2',
            'include_no_due': '1', 'new_task_on': '1', 'new_task_jingle': jingle.pk, 'quiet_mode': 'overdue', 'add_period': '1',
        })
        pager.refresh_from_db()
        self.assertEqual((pager.follow_list, pager.order, pager.per_screen, pager.new_task_jingle, pager.overdue_on),
                         (self.kitchen, 'new', 2, jingle, False))
        self.assertEqual(PagerNotice.objects.count(), 1)  # what was already there doesn't buzz
        period = pager.quiet_periods.get()
        self.client.post(f'/pagers/{pager.slug}/', {
            'name': 'Kitchen pager', 'follow': 'list', 'follow_list': self.kitchen.pk, 'quiet_on': '1', 'include_no_due': '1',
            f'period-{period.pk}-name': 'Service', f'period-{period.pk}-start': '10:30', f'period-{period.pk}-end': '12:00',
            f'period-{period.pk}-days': ['6'],
        })
        period.refresh_from_db()
        self.assertEqual((period.name, period.start, period.days), ('Service', time(10, 30), [6]))
        page = self.client.get(f'/pagers/{pager.slug}/')
        self.assertContains(page, 'Quiet from 10:30 AM until 12:00 PM, Sunday.')
        self.assertContains(page, 'Order flour')
        self.assertContains(self.client.get('/pagers/'), 'KITCHEN')
        self.assertContains(self.client.get(f'/lists/{self.kitchen.pk}/'), 'Kitchen pager follows this list')

        self.client.post(f'/pagers/{pager.slug}/buzz/')
        token = pager.issue_token()
        sounds = self.client.get(f'/api/pagers/{pager.slug}/tasks', HTTP_AUTHORIZATION=f'Bearer {token}').json()['sounds']
        self.assertEqual(sounds[0]['event'], 'test')
        self.client.post(f'/pagers/{pager.slug}/unpair/')
        self.assertFalse(Pager.objects.exists())

    def test_jingle_editor(self):
        self.assertContains(self.client.get('/pagers/jingles/'), 'Bell Tower chime')
        steps = [7, -1, 4, -1, 0] + [-1] * 11
        resp = self.client.post('/pagers/jingles/', {'name': 'Doorbell', 'bpm': '144', 'steps': json.dumps(steps)})
        jingle = Jingle.objects.get(name='Doorbell')
        self.assertRedirects(resp, f'/pagers/jingles/?j={jingle.pk}')
        self.assertEqual((jingle.bpm, jingle.steps), (144, steps))
        self.assertContains(self.client.get(f'/pagers/jingles/?j={jingle.pk}'), '&quot;tones&quot;')
        self.client.post('/pagers/jingles/', {'id': jingle.pk, 'delete': '1'})
        self.assertFalse(Jingle.objects.filter(name='Doorbell').exists())
