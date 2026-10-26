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


def user_can_view_ticket(user, ticket):
    """Whether ``user`` may see the given ticket and everything on it
    (comments, follow-ups, attachments).

    Staff (as defined by ``is_helpdesk_staff``) and superusers always can;
    everyone else only as a stakeholder of that specific ticket: the
    submitter (by e-mail match), the assigned agent, or a CC recipient.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or is_helpdesk_staff(user):
        return True
    if ticket.assigned_to_id == user.id:
        return True
    if (ticket.submitter_email and user.email and
            ticket.submitter_email.lower() == user.email.lower()):
        return True
    if ticket.ticketcc_set.filter(user=user, can_view=True).exists():
        return True
    if (user.email and
            ticket.ticketcc_set.filter(email__iexact=user.email,
                                       can_view=True).exists()):
        return True
    return False
