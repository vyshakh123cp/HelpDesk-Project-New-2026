from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from helpdesk.models import Queue, Ticket
from helpdesk.query import query_to_base64
from helpdesk.tests.helpers import get_staff_user


class QueryTests(TestCase):
    def setUp(self):
        self.queue = Queue.objects.create(
            title="Test queue",
            slug="test_queue",
            allow_public_submission=True,
        )
        self.queue.save()

        self.user = get_staff_user()

    def loginUser(self, is_staff=True):
        """Create a staff user and login"""
        User = get_user_model()
        self.user = User.objects.create(
            username='User_1',
            is_staff=is_staff,
        )
        self.user.set_password('pass')
        self.user.save()
        self.client.login(username='User_1', password='pass')

    def test_query_basic(self):
        self.loginUser()
        query = query_to_base64({})
        response = self.client.get(
            reverse('helpdesk:datatables_ticket_list', args=[query]))
        resp_json = response.json()
        self.assertEqual(
            resp_json,
            {
                "data":
                [{"ticket": "1 [test_queue-1]", "id": 1, "priority": 3, "queue": {"title": "Test queue", "id": 1}, "status": "Open", "created": resp_json["data"][0]["created"], "due_date": None, "assigned_to": "None", "submitter": None, "row_class": "", "time_spent": ""},
                 {"ticket": "2 [test_queue-2]", "id": 2, "priority": 3, "queue": {"title": "Test queue", "id": 1}, "status": "Open", "created": resp_json["data"][1]["created"], "due_date": None, "assigned_to": "None", "submitter": None, "row_class": "", "time_spent": ""}],
                "recordsFiltered": 2,
                "recordsTotal": 2,
                "draw": 0,
            },
        )
