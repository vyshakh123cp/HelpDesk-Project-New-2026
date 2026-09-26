from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from helpdesk.decorators import is_helpdesk_staff
from django.core.exceptions import PermissionDenied



class MustBeStaffMixin(LoginRequiredMixin, UserPassesTestMixin):
    def test_func(self):
        return is_helpdesk_staff(self.request.user)


def ticket_perm_check(request, ticket):
    user = request.user
    # if user.is_superuser or user == ticket.assigned_to or ticket.is_public:
    if user.is_superuser or user == ticket.assigned_to or user.is_staff:
        return True
    raise PermissionDenied("You do not have permission to edit this ticket.")
