from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import Profile

from .models import Activity, List, Organization, Project, Task


class ProjectApiTests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user('dana', first_name='Dana', last_name='Kowal', is_staff=True)
        self.planner = User.objects.create_user('pat')
        Profile.set_role(self.planner, 'planner')
        self.member = User.objects.create_user('bob')
        self.client.force_authenticate(self.admin)

    def test_create_project_with_lists_and_sections(self):
        resp = self.client.post('/api/projects/', {
            'name': 'Harvest Fair', 'starts_on': '2030-09-12', 'location': 'Riverside Park',
            'lists': [
                {'name': 'Planning', 'kind': 'planning', 'sections': ['Two weeks out', 'Day of']},
                {'name': 'Kitchen', 'kind': 'role', 'users': ['bob'], 'source_label': 'Town Hall role: Kitchen'},
            ],
        }, format='json')
        self.assertEqual(resp.status_code, 201, resp.data)
        project = Project.objects.get()
        self.assertEqual([lst['name'] for lst in resp.data['lists']], ['Planning', 'Kitchen'])
        planning, kitchen = project.lists.all()
        self.assertEqual([s.name for s in planning.sections.all()], ['Two weeks out', 'Day of'])
        self.assertTrue(kitchen.is_member(self.member))
        self.assertEqual(resp.data['archives_on'], str(project.starts_on + timedelta(days=Organization.get().archive_after_days)))

        section = planning.sections.first()
        task = self.client.post('/api/tasks/', {
            'list': planning.pk, 'section': section.pk, 'title': 'Book the tent', 'tag': 'Rentals', 'due_at': '2030-09-01T10:00:00Z',
        }, format='json').data
        self.assertEqual((task['section'], task['tag'], task['came_from']), (section.pk, 'Rentals', 'Made here by Dana Kowal'))
        other = self.client.post('/api/sections/', {'list': kitchen.pk, 'name': 'Prep'}, format='json').data
        resp = self.client.patch(f'/api/tasks/{task["id"]}/', {'section': other['id']}, format='json')
        self.assertEqual(resp.status_code, 400)  # a section of another list

        self.assertEqual(len(self.client.get(f'/api/tasks/?project={project.pk}').data['results']), 1)
        self.assertEqual(len(self.client.get(f'/api/lists/?project={project.pk}').data['results']), 2)

    def test_who_sees_what(self):
        project = Project.objects.create(name='Fair')
        kitchen = List.objects.create(name='Kitchen', project=project)
        List.objects.create(name='Planning', project=project)
        kitchen.add_member(self.member)

        self.client.force_authenticate(self.member)
        data = self.client.get('/api/projects/').data['results']
        self.assertEqual([lst['name'] for lst in data[0]['lists']], ['Kitchen'])
        self.assertEqual(self.client.post('/api/projects/', {'name': 'Mine'}, format='json').status_code, 403)
        self.assertEqual(self.client.post('/api/lists/', {'name': 'Sneaky', 'project': project.pk}, format='json').status_code, 403)
        self.assertEqual(self.client.post('/api/lists/', {'name': 'My own'}, format='json').status_code, 201)

        self.client.force_authenticate(self.planner)
        self.assertEqual(len(self.client.get('/api/lists/').data['results']), 3)
        self.assertEqual(self.client.post('/api/tasks/', {'list': kitchen.pk, 'title': 'Order flour'}, format='json').status_code, 201)

    def test_archive_and_restore(self):
        project = Project.objects.create(name='Fair')
        lst = List.objects.create(name='Kitchen', project=project)
        Task.objects.create(title='Open', list=lst)
        self.assertEqual(self.client.post(f'/api/projects/{project.pk}/archive/').status_code, 200)
        self.assertEqual(self.client.get('/api/projects/').data['results'], [])
        self.assertEqual(self.client.get('/api/tasks/?active=true').data['results'], [])
        self.assertEqual(len(self.client.get('/api/projects/?archived=true').data['results']), 1)
        self.client.post(f'/api/projects/{project.pk}/restore/')
        self.assertEqual(len(self.client.get('/api/tasks/?active=true').data['results']), 1)

    def test_comments_and_activity(self):
        project = Project.objects.create(name='Fair')
        lst = List.objects.create(name='Kitchen', project=project)
        task = Task.objects.create(title='Order flour', list=lst)
        self.client.post(f'/api/tasks/{task.pk}/comments/', {'body': 'Ordered.'}, format='json')
        self.assertEqual(self.client.get(f'/api/tasks/{task.pk}/comments/').data[0]['body'], 'Ordered.')
        self.client.patch(f'/api/tasks/{task.pk}/', {'completed': True}, format='json')
        self.assertTrue(Activity.objects.filter(project=project, text='checked off "Order flour"', actor='Dana Kowal').exists())


class ProjectPagesTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('dana', first_name='Dana', is_staff=True)
        self.member = User.objects.create_user('bob')
        self.client.force_login(self.admin)

    def test_project_pages(self):
        resp = self.client.post('/projects/new/', {'name': 'Harvest Fair', 'starts_on': '2030-09-12', 'location': 'Riverside Park'})
        project = Project.objects.get()
        self.assertRedirects(resp, f'/projects/{project.pk}/')
        self.client.post('/lists/new/', {'name': 'Kitchen', 'project': project.pk, 'users': [self.member.pk]})
        kitchen = project.lists.get()
        self.assertTrue(kitchen.is_member(self.member))
        Task.objects.create(title='Order flour', list=kitchen, due_at=timezone.now() - timedelta(days=1))

        page = self.client.get(f'/projects/{project.pk}/')
        for text in ('Harvest Fair', 'Riverside Park', '1 list · 2 people · 1 task', '1 overdue', 'Overdue: Order flour', 'Archives itself'):
            self.assertContains(page, text)
        self.assertContains(self.client.get('/projects/'), 'Harvest Fair')
        page = self.client.get(f'/lists/{kitchen.pk}/')
        self.assertContains(page, 'Harvest Fair · list 1 of 1')
        self.assertContains(page, 'No sections')

        self.client.post(f'/lists/{kitchen.pk}/section/', {'name': 'Prep'})
        section = kitchen.sections.get()
        self.client.post(f'/sections/{section.pk}/rename/', {'name': 'Prep day'})
        self.assertContains(self.client.get(f'/lists/{kitchen.pk}/?show=open'), 'Prep day')

        other = User.objects.create_user('carol')
        self.client.post(f'/projects/{project.pk}/share/', {'users': [other.pk]})
        self.assertTrue(kitchen.is_member(other))

        self.client.post(f'/projects/{project.pk}/archive/')
        self.assertContains(self.client.get('/projects/'), 'Recently archived')
        self.assertContains(self.client.get('/projects/?show=archived'), 'Harvest Fair')
        self.client.post(f'/projects/{project.pk}/restore/')
        self.assertFalse(Project.objects.get().is_archived)

    def test_member_sees_only_shared_lists(self):
        project = Project.objects.create(name='Fair')
        kitchen = List.objects.create(name='Kitchen', project=project)
        planning = List.objects.create(name='Planning', project=project)
        kitchen.add_member(self.member)
        hidden = Project.objects.create(name='Secret gala')
        List.objects.create(name='Budget', project=hidden)
        self.client.force_login(self.member)
        page = self.client.get('/projects/')
        self.assertContains(page, 'Fair')
        self.assertNotContains(page, 'Secret gala')
        self.assertNotContains(page, 'New project')
        page = self.client.get(f'/projects/{project.pk}/')
        self.assertContains(page, 'Kitchen')
        self.assertNotContains(page, 'Planning')
        self.assertEqual(self.client.get(f'/lists/{planning.pk}/').status_code, 404)
        self.assertEqual(self.client.get(f'/projects/{hidden.pk}/').status_code, 404)


class SettingsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('dana', password='old-password-1', is_staff=True)
        self.client.force_login(self.admin)

    def test_save_settings(self):
        self.client.post('/settings/save/', {
            'name': 'Riverside Hall', 'time_zone': 'America/Vancouver', 'archive_after_days': '5', 'delete_archived_days': '90',
            'pager_per_screen': '4', 'template-new': 'Open, Close',
        })
        org = Organization.get()
        self.assertEqual((org.name, org.time_zone, org.archive_after_days, org.pager_per_screen), ('Riverside Hall', 'America/Vancouver', 5, 4))
        self.assertFalse(org.archive_done_lists)  # un-ticked
        page = self.client.get('/settings/')
        self.assertContains(page, 'Riverside Hall')
        self.assertContains(page, 'Open / Close')

    def test_people(self):
        resp = self.client.post('/settings/invite/', {'full_name': 'Sam Okafor', 'email': 'sam@example.org', 'role': 'planner'}, follow=True)
        sam = User.objects.get(email='sam@example.org')
        self.assertEqual((sam.first_name, Profile.role_of(sam)), ('Sam', 'planner'))
        self.assertContains(resp, 'temporary password')
        self.client.post('/settings/role/', {'user': sam.pk, 'role': 'admin'})
        sam.refresh_from_db()
        self.assertTrue(sam.is_staff)
        self.client.post('/settings/role/', {'user': self.admin.pk, 'role': 'member'})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_staff)  # can't demote yourself

        self.client.logout()
        self.assertTrue(self.client.login(username='SAM@example.org', password='x') is False)
        member = User.objects.create_user('bob')
        self.client.force_login(member)
        self.assertEqual(self.client.post('/settings/save/', {'name': 'Hacked'}).status_code, 403)
        self.assertEqual(self.client.post('/settings/invite/', {'email': 'x@example.org'}).status_code, 403)

    def test_sign_in_with_email_and_change_password(self):
        self.admin.email = 'dana@example.org'
        self.admin.save()
        self.client.logout()
        self.assertContains(self.client.get('/accounts/login/'), 'Email or username')
        self.client.post('/accounts/login/', {'username': 'Dana@Example.org', 'password': 'old-password-1'})
        self.assertEqual(self.client.get('/').status_code, 200)
        self.client.post('/settings/password/', {'current': 'old-password-1', 'new': 'a-much-better-pass-2'})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password('a-much-better-pass-2'))
        self.assertEqual(self.client.get('/').status_code, 200)  # still signed in
