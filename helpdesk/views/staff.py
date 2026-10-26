from ..lib import format_time_spent
from ..templated_email import send_templated_mail
from collections import defaultdict
from copy import deepcopy
from datetime import datetime, time, timedelta
from urllib.parse import urlencode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import Group, User
from django.contrib.auth.views import redirect_to_login
from django.contrib.contenttypes.models import ContentType
from django.core import signing
from django.core.mail import EmailMessage, send_mail, EmailMultiAlternatives
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.handlers.wsgi import WSGIRequest
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.core.validators import validate_email
from django.db.models import (
    Case,
    Count,
    Q,
    Sum,
    When,
)
from django.forms import HiddenInput, inlineformset_factory, TextInput
from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect, JsonResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe
from django.utils.timezone import make_aware
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.csrf import requires_csrf_token
from django.views.decorators.http import require_POST
from django.views.generic.edit import FormView, UpdateView
from helpdesk import settings as helpdesk_settings
from helpdesk.views.permissions import ticket_perm_check  # Adjust the path as necessary


from helpdesk.decorators import (
    helpdesk_staff_member_required,
    helpdesk_superuser_required,
    is_helpdesk_staff,
    is_helpdesk_manager,
    superuser_required
)
from helpdesk.forms import (
    ChecklistForm,
    QueueForm,
    ChecklistTemplateForm,
    CreateChecklistForm,
    CUSTOMFIELD_DATE_FORMAT,
    EditFollowUpForm,
    EditTicketForm,
    EmailIgnoreForm,
    FormControlDeleteFormSet,
    MultipleTicketSelectForm,
    TicketCCEmailForm,
    TicketCCForm,
    TicketCCUserForm,
    TicketDependencyForm,
    TicketForm,
    TicketResolvesForm,
    UserSettingsForm
)
from helpdesk.lib import queue_template_context, safe_template_context
from helpdesk.models import (
    Checklist,
    ChecklistTask,
    ChecklistTemplate,
    CustomField,
    FollowUp,
    FollowUpAttachment,
    IgnoreEmail,
    PreSetReply,
    Queue,
    SavedSearch,
    Ticket,
    TicketCC,
    TicketCustomFieldValue,
    TicketDependency,
    UserSettings, SentEmail, SentEmail, SentEmailAttachment
)
from helpdesk.query import get_query_class, query_from_base64, query_to_base64
from helpdesk.user import HelpdeskUser
from helpdesk.update_ticket import update_ticket, subscribe_to_ticket_updates, return_ticketccstring_and_show_subscribe
import helpdesk.views.abstract_views as abstract_views
from helpdesk.views.permissions import MustBeStaffMixin, user_can_view_ticket
import json
import mimetypes
import os
import re
from rest_framework import status
from rest_framework.decorators import api_view
import typing

DATE_RE: re.Pattern = re.compile(
    r'(?P<month>\d{1,2})/(?P<day>\d{1,2})/(?P<year>\d{4})$'
)

User = get_user_model()
Query = get_query_class()

if helpdesk_settings.HELPDESK_ALLOW_NON_STAFF_TICKET_UPDATE:
    # treat 'normal' users like 'staff'
    staff_member_required = user_passes_test(
        lambda u: u.is_authenticated and u.is_active)
else:
    staff_member_required = user_passes_test(
        lambda u: u.is_authenticated and u.is_active and u.is_staff)


def _get_queue_choices(queues):
    """Return list of `choices` array for html form for given queues

    idea is to return only one choice if there is only one queue or add empty
    choice at the beginning of the list, if there are more queues
    """

    queue_choices = []
    if len(queues) > 1:
        queue_choices = [('', '--------')]
    queue_choices += [(q.id, q.title) for q in queues]
    return queue_choices


@helpdesk_staff_member_required
def dashboard(request):
    if request.user.is_authenticated and hasattr(request.user, 'usersettings_helpdesk'):
        tickets_per_page = request.user.usersettings_helpdesk.tickets_per_page
    else:
        tickets_per_page = 25

    # Get page numbers from query parameters, defaulting to 1
    user_tickets_page = request.GET.get(_('ut_page'), 1)
    user_tickets_closed_resolved_page = request.GET.get(_('utcr_page'), 1)
    unassigned_tickets_page = request.GET.get(_('ut_page_unassigned'), 1)  # Page for unassigned tickets

    huser = HelpdeskUser(request.user)
    active_tickets = Ticket.objects.select_related('queue').exclude(
        status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS],
    )

    # Get the count of all open tickets
    open_tickets_count = active_tickets.count()
    # Get the count of unassigned tickets
    unassigned_tickets_count = active_tickets.filter(assigned_to__isnull=True).count()

    open_assigned_tickets_count = Ticket.objects.filter(
        assigned_to__isnull=False,
        status__in=[Ticket.OPEN_STATUS, Ticket.REOPENED_STATUS]
    ).count()

    # Get the count of closed tickets
    closed_tickets_count = Ticket.objects.filter(status=Ticket.CLOSED_STATUS).count()

    if request.user.is_superuser:
        # Superusers see all tickets and unassigned tickets
        tickets = active_tickets.filter(
            assigned_to=request.user,
        )
        tickets_closed_resolved = Ticket.objects.select_related('queue').filter(status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS]).order_by('-created')
        unassigned_tickets = active_tickets.filter(assigned_to__isnull=True).order_by('-created')
        all_tickets_reported_by_current_user = Ticket.objects.select_related('queue').filter(
            submitter_email=request.user.email
        ).exclude(status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS])
    else:
        # Regular staff only see their assigned tickets and unassigned tickets
        tickets = active_tickets.filter(
            assigned_to=request.user,
        )
        tickets_closed_resolved = Ticket.objects.select_related('queue').filter(
            assigned_to=request.user,
            status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS]
        )
        unassigned_tickets = active_tickets.filter(
            assigned_to__isnull=True
        )
        all_tickets_reported_by_current_user = []

    user_queues = huser.get_queues()

    # Filter tickets in queues accessible by the user
    tickets_in_queues = Ticket.objects.filter(
        queue__in=user_queues,
    )

    # Pagination for assigned tickets
    paginator = Paginator(tickets, tickets_per_page)
    try:
        tickets = paginator.page(user_tickets_page)
    except PageNotAnInteger:
        tickets = paginator.page(1)
    except EmptyPage:
        tickets = paginator.page(paginator.num_pages)

    # Pagination for closed & resolved tickets
    paginator = Paginator(tickets_closed_resolved, tickets_per_page)
    try:
        tickets_closed_resolved = paginator.page(user_tickets_closed_resolved_page)
    except PageNotAnInteger:
        tickets_closed_resolved = paginator.page(1)
    except EmptyPage:
        tickets_closed_resolved = paginator.page(paginator.num_pages)

    # Pagination for unassigned tickets
    paginator = Paginator(unassigned_tickets, tickets_per_page)
    try:
        unassigned_tickets = paginator.page(unassigned_tickets_page)
    except PageNotAnInteger:
        unassigned_tickets = paginator.page(1)
    except EmptyPage:
        unassigned_tickets = paginator.page(paginator.num_pages)

    # Check if the user is a manager
    context = {
        'user_tickets': tickets,
        'user_tickets_closed_resolved': tickets_closed_resolved,
        'unassigned_tickets': unassigned_tickets,  # Now paginated
        'all_tickets_reported_by_current_user': all_tickets_reported_by_current_user,
        'is_manager': is_helpdesk_manager(request.user),
        'open_tickets_count': open_tickets_count,  # Include the open tickets count
        'unassigned_tickets_count': unassigned_tickets_count,  # Include the unassigned tickets count
        'closed_tickets_count': closed_tickets_count,  # Include the closed tickets count
        'open_assigned_tickets_count': open_assigned_tickets_count, # Include the open unassigned tickets count
    }

    return render(request, 'helpdesk/dashboard.html', context)

@helpdesk_staff_member_required
def unassigned_list(request):
    if request.user.is_authenticated and hasattr(request.user, 'usersettings_helpdesk'):
        tickets_per_page = request.user.usersettings_helpdesk.tickets_per_page
    else:
        tickets_per_page = 25

    unassigned_tickets_page = request.GET.get(_('ut_page_unassigned'), 1)
    search_query = request.GET.get('search', '')
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')
    queue_id = request.GET.get('queue', '')

    active_tickets = Ticket.objects.select_related('queue').exclude(
        status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS],
    )

    if request.user.is_superuser:
        unassigned_tickets = active_tickets.filter(assigned_to__isnull=True)

        if search_query:
            unassigned_tickets = unassigned_tickets.filter(
                Q(title__icontains=search_query) | Q(description__icontains=search_query)
            )

        if start_date and end_date:
            unassigned_tickets = unassigned_tickets.filter(
                created__date__range=[start_date, end_date]
            )

        if queue_id:
            unassigned_tickets = unassigned_tickets.filter(queue__id=queue_id)

        unassigned_tickets = unassigned_tickets.order_by('-created')

    # Pagination
    paginator = Paginator(unassigned_tickets, tickets_per_page)
    try:
        unassigned_tickets = paginator.page(unassigned_tickets_page)
    except PageNotAnInteger:
        unassigned_tickets = paginator.page(1)
    except EmptyPage:
        unassigned_tickets = paginator.page(paginator.num_pages)

    queues = Queue.objects.all()

    context = {
        'unassigned_tickets': unassigned_tickets,
        # Header count: the filtered total versus the unfiltered
        # active-unassigned total (dashboard's definition: no owner and not
        # closed/resolved), so the page can say "12 of 340 ticket(s) match
        # the current filters" while search/date/queue filters narrow it.
        'filtered_ticket_count': paginator.count,
        'total_ticket_count': Ticket.objects.filter(
            assigned_to__isnull=True,
        ).exclude(
            status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS],
        ).count(),
        'filters_active': bool(search_query or start_date or end_date or queue_id),
        'is_manager': is_helpdesk_manager(request.user),
        'search_query': search_query,
        'start_date': start_date,
        'end_date': end_date,
        'queue_id': queue_id,
        'queues': queues,
    }
    return render(request, 'helpdesk/unassigned_list.html', context)

@helpdesk_staff_member_required
def system_settings(request):
    context = {
        'is_manager': is_helpdesk_manager(request.user),
    }
    return render(request, 'helpdesk/system_settings.html', context)

@helpdesk_staff_member_required
def closed_list(request):
    tickets_per_page = 25

    user_tickets_closed_resolved_page = request.GET.get(_('utcr_page'), 1)

    if request.user.is_superuser:
        tickets_closed_resolved = Ticket.objects.select_related('queue').filter(
            status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS]
        )

    # Pagination for closed & resolved tickets
    paginator = Paginator(tickets_closed_resolved, tickets_per_page)
    try:
        tickets_closed_resolved = paginator.page(user_tickets_closed_resolved_page)
    except PageNotAnInteger:
        tickets_closed_resolved = paginator.page(1)
    except EmptyPage:
        tickets_closed_resolved = paginator.page(paginator.num_pages)

    # Check if the user is a manager
    context = {
        'user_tickets_closed_resolved': tickets_closed_resolved,
        'is_manager': is_helpdesk_manager(request.user),
    }
    return render(request, 'helpdesk/closed_list.html', context)


@helpdesk_staff_member_required
def reopened_list(request):
    """List tickets whose status is Reopened.

    An incoming e-mail can re-open a closed ticket; staff (and especially
    admins) need one place to see those tickets so they can re-assign
    them if the previous assignee is no longer active.
    """
    User = get_user_model()
    tickets_per_page = 25
    page_number = request.GET.get('page', 1)

    search_query = request.GET.get('search', '').strip()
    assigned_to_filter = request.GET.get('assigned_to', '').strip()

    reopened_users = User.objects.filter(
        id__in=Ticket.objects.filter(
            status=Ticket.REOPENED_STATUS,
            assigned_to__isnull=False,
        ).values_list('assigned_to', flat=True)
    ).distinct().order_by('first_name', 'last_name')

    tickets_qs = Ticket.objects.select_related('queue', 'assigned_to').filter(
        status=Ticket.REOPENED_STATUS,
    ).order_by('-id')

    # Header badge denominator: the unfiltered reopened total, counted
    # before the search/assignee filters narrow the queryset below.
    total_ticket_count = tickets_qs.count()

    if assigned_to_filter:
        tickets_qs = tickets_qs.filter(assigned_to=assigned_to_filter)

    if search_query:
        tickets_qs = tickets_qs.filter(
            Q(title__icontains=search_query) |
            Q(description__icontains=search_query) |
            Q(id__icontains=search_query)
        )

    paginator = Paginator(tickets_qs, tickets_per_page)
    try:
        tickets_page = paginator.page(page_number)
    except PageNotAnInteger:
        tickets_page = paginator.page(1)
    except EmptyPage:
        tickets_page = paginator.page(paginator.num_pages)

    context = {
        'reopened_tickets': tickets_page,
        # Header count: filtered total vs. all reopened tickets, so the page
        # can say "12 of 340 ticket(s) match the current filters" while
        # search or assignee filters are narrowing the list.
        'filtered_ticket_count': paginator.count,
        'total_ticket_count': total_ticket_count,
        'filters_active': bool(search_query or assigned_to_filter),
        'is_manager': is_helpdesk_manager(request.user),
        'search_query': search_query,
        'assigned_to_filter': assigned_to_filter,
        'reopened_users': reopened_users,
    }
    return render(request, 'helpdesk/reopened_list.html', context)

@helpdesk_staff_member_required
def open_assigned_list(request):
    User = get_user_model()
    tickets_per_page = 25
    page_number = request.GET.get('page', 1)

    search_query = request.GET.get('search', '').strip()
    assigned_to_filter = request.GET.get('assigned_to', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    # ? Get all users with currently assigned open tickets, ordered alphabetically
    assigned_users = User.objects.filter(
        id__in=Ticket.objects.filter(
            status=Ticket.OPEN_STATUS,
            assigned_to__isnull=False
        ).values_list('assigned_to', flat=True)
    ).distinct().order_by('first_name', 'last_name')

    # ? Base ticket queryset
    # Tickets are listed by ticket number, newest first and decreasing, so
    # the most recently opened assigned tickets appear at the top.
    tickets_qs = Ticket.objects.select_related('queue', 'assigned_to').filter(
        status=Ticket.OPEN_STATUS,
        assigned_to__isnull=False
    ).order_by('-id')

    # ?? Apply filters
    if assigned_to_filter:
        tickets_qs = tickets_qs.filter(assigned_to=assigned_to_filter)

    if start_date:
        tickets_qs = tickets_qs.filter(created__date__gte=start_date)

    if end_date:
        tickets_qs = tickets_qs.filter(created__date__lte=end_date)

    if search_query:
        tickets_qs = tickets_qs.filter(
            Q(title__icontains=search_query) |
            Q(description__icontains=search_query) |
            Q(id__icontains=search_query)
        )

    # ?? Pagination
    paginator = Paginator(tickets_qs, tickets_per_page)
    try:
        tickets_page = paginator.page(page_number)
    except PageNotAnInteger:
        tickets_page = paginator.page(1)
    except EmptyPage:
        tickets_page = paginator.page(paginator.num_pages)

    context = {
        'open_tickets': tickets_page,
        # Header count: filtered total vs the unfiltered open+assigned total,
        # so the page shows "12 of 340 ticket(s) match the current filters"
        # while search/assignee/date filters are narrowing the list.
        'filtered_ticket_count': paginator.count,
        'total_ticket_count': Ticket.objects.filter(
            status=Ticket.OPEN_STATUS,
            assigned_to__isnull=False,
        ).count(),
        'filters_active': bool(
            search_query or assigned_to_filter or start_date or end_date),
        'is_manager': is_helpdesk_manager(request.user),
        'search_query': search_query,
        'assigned_to_filter': assigned_to_filter,
        'start_date': start_date,
        'end_date': end_date,
        'assigned_users': assigned_users,
    }

    return render(request, 'helpdesk/open_ticket_list.html', context)


@helpdesk_staff_member_required
@require_POST
def close_selected_tickets(request):
    """Bulk-close the tickets ticked on the open assigned tickets list.

    Only tickets that can appear on that page - still open and assigned,
    in a queue the user may access - are closable here, so tampered form
    data can't close arbitrary tickets. Records a follow-up on each
    closed ticket so the history shows who closed it and when.
    """
    list_url = reverse('helpdesk:open_assigned_list')
    ticket_ids = request.POST.getlist('ticket_id')

    if not ticket_ids:
        messages.warning(request, _('No tickets were selected.'))
        return HttpResponseRedirect(list_url)

    huser = HelpdeskUser(request.user)
    closable = Ticket.objects.filter(
        id__in=ticket_ids,
        status=Ticket.OPEN_STATUS,
        assigned_to__isnull=False,
        queue__in=huser.get_queues(),
    )

    followups = []
    for ticket in closable:
        ticket.status = Ticket.CLOSED_STATUS
        ticket.save()
        followups.append(FollowUp(
            ticket=ticket,
            title=_('Closed'),
            comment=_('Ticket closed in bulk from the open assigned '
                      'tickets list.'),
            user=request.user,
            new_status=Ticket.CLOSED_STATUS,
        ))
    FollowUp.objects.bulk_create(followups)

    closed_count = len(followups)
    if closed_count:
        messages.success(request, ngettext(
            '%d ticket closed.', '%d tickets closed.', closed_count
        ) % closed_count)
    else:
        messages.warning(request, _(
            'None of the selected tickets could be closed.'))

    return HttpResponseRedirect(list_url)


@helpdesk_staff_member_required
def send_custom_email(request):
    if request.method == 'POST':
        subject = request.POST.get('subject')
        message = request.POST.get('message')
        to_email_raw = request.POST.get('to_email')
        cc_raw = request.POST.get('cc', '')
        bcc_raw = request.POST.get('bcc', '')
        attachments = request.FILES.getlist('attachments')

        user = request.user
        profile = getattr(user, 'profile', None)

        name_prefix = f"{profile.name_prefix} " if profile and profile.name_prefix else ""
        full_name = f"{name_prefix}{user.get_full_name()}"
        designation = profile.designation if profile and profile.designation else ""
        phone = profile.phone_number if profile and profile.phone_number else "N/A"

        # Signature
        signature_html = format_html("""
            <hr>
            <div style="font-family:sans-serif;font-size:14px; line-height: 1.2rem;">
            Thanking you<br><br>
            {full_name}<br>
            {designation}<br>
            Phone : {phone}<br><br>
            <strong>P Mohan & Associates LLP</strong><br>
            <strong>Chartered Accountants</strong><br><br>
            <strong>Tellicherry Office</strong><br>
            Office No. CS-1 | Jubilee Complex | Thalassery - 670101 | Kannur | Kerala | India <br>
            Ph(O):+91 4902322832, 8891022832<br>
            <a href="mailto:info@pmallp.in">info@pmallp.in</a><br><br>
            <strong>Bangalore Office</strong><br>
            Office No.1098 | 2nd Floor, Near Poorna Pragna School | New Tippasandra - 560075 | Bangalore | Karnataka | India <br>
            Ph(O): +91 8029710457 | 7356837077<br>
            <a href="mailto:blrca@pmallp.in">blrca@pmallp.in</a>
            </div>
        """, full_name=full_name, designation=designation, phone=phone)

        # Format message
        escaped_message = escape(message).replace('\n', '<br>')
        formatted_message = format_html(
            "<p style='font-family:sans-serif;font-size:15px;'>{}</p>{}",
            mark_safe(escaped_message),
            signature_html
        )

        # Split emails
        to_emails = [e.strip() for e in to_email_raw.split(',') if e.strip()]
        cc_emails = [e.strip() for e in cc_raw.split(',') if e.strip()]
        bcc_emails = [e.strip() for e in bcc_raw.split(',') if e.strip()]

        if not (to_emails or cc_emails or bcc_emails):
            messages.error(request, "Please provide at least one recipient.")
            return redirect('helpdesk:send_email')

        # ?? CREATE EMAIL RECORD FIRST (important)
        sent_email = SentEmail.objects.create(
            user=user,
            to_email=", ".join(to_emails),
            cc=", ".join(cc_emails),
            bcc=", ".join(bcc_emails),
            subject=subject,
            message=message
        )

        # ?? Attachment handling
        MAX_ATTACHMENT_SIZE = 5 * 1024 * 1024  # 5MB

        attached_files = []
        linked_files = []

        for file in attachments:
            if file.size <= MAX_ATTACHMENT_SIZE:
                attached_files.append(file)
            else:
                attachment_obj = SentEmailAttachment.objects.create(
                    email=sent_email,
                    file=file
                )
                # Signed token link instead of the raw ``/media/`` URL:
                # ``/media/`` is blocked at the web server, and recipients
                # of this email are external people with no login here -
                # the token authorises exactly this email + attachment
                # pair for whoever holds the link.
                token = signing.dumps(
                    {'e': sent_email.id, 'a': attachment_obj.id})
                file_url = request.build_absolute_uri(
                    reverse('helpdesk:sent_email_attachment_view',
                            args=[sent_email.id, attachment_obj.id])
                    + '?' + urlencode({'token': token})
                )
                linked_files.append((file.name, file_url))

        # Add large file links to email body
        if linked_files:
            links_html = "<br><br><b>Attachments (Download Links):</b><br>"
            for name, url in linked_files:
                links_html += f'<a href="{url}" target="_blank">{name}</a><br>'

            formatted_message = format_html(
                "{}{}",
                formatted_message,
                mark_safe(links_html)
            )

        # Send email
#        from_email = settings.EMAIL_HOST_USER
        from_email = "P Mohan & Associates LLP <info@pmallp.in>"
        
        email = EmailMessage(
            subject=subject,
            body=formatted_message,
            from_email=from_email,
            to=to_emails,
            cc=cc_emails,
            bcc=bcc_emails,
        )
        email.content_subtype = "html"

        # Attach only small files
        for file in attached_files:
            email.attach(file.name, file.read(), file.content_type)

        try:
            email.send()
            messages.success(request, "Email sent successfully!")

            # Save small attachments also
            for file in attached_files:
                SentEmailAttachment.objects.create(
                    email=sent_email,
                    file=file
                )

        except Exception as e:
            messages.error(request, f"Failed to send email: {str(e)}")

        return redirect('helpdesk:sent_emails')

    # GET
    previous_emails = SentEmail.objects.values_list('to_email', flat=True).distinct()

    return render(request, 'helpdesk/send_mail.html', {
        'suggested_emails': list(previous_emails),
        'is_manager': is_helpdesk_manager(request.user)
    })

@helpdesk_staff_member_required
def forward_ticket_email(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)

    # Permission check
    if not request.user.is_staff:
        return HttpResponseForbidden("Not allowed")

    if request.method == "POST":
        raw_emails = request.POST.get("to_emails", "")

        # Parse and validate multiple emails
        to_emails = []
        for email in raw_emails.split(","):
            email = email.strip()
            if not email:
                continue
            try:
                validate_email(email)
                to_emails.append(email)
            except ValidationError:
                pass

        if not to_emails:
            return HttpResponseForbidden("No valid email addresses")

        subject = f"FWD: {ticket.title}"

        # Plain text body
        text_body = f""" {ticket.description_plain or ticket.description or ''} """

        # HTML body
        html_body = f""" {ticket.description_html or ''} """

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=to_emails,
            reply_to=[ticket.submitter_email] if ticket.submitter_email else None,
        )

        # Attach HTML version if available
        if ticket.description_html:
            email.attach_alternative(html_body, "text/html")

        # Attach ticket attachments
        for followup in ticket.followup_set.all():
            for attachment in followup.followupattachment_set.all():
                if attachment.file:
                    attachment.file.open("rb")
                    email.attach(
                        attachment.filename or attachment.file.name,
                        attachment.file.read(),
                        attachment.mime_type or "application/octet-stream",
                    )
                    attachment.file.close()


        email.send(fail_silently=False)

        return redirect("helpdesk:view", ticket_id=ticket.id)

@helpdesk_staff_member_required
def view_sent_emails(request):
    # Base queryset
    if request.user.is_superuser:
        emails = SentEmail.objects.all()
    else:
        emails = SentEmail.objects.filter(user=request.user)

    # --- Search functionality (only for superuser) ---
    if request.user.is_superuser:
        search_query = request.GET.get('q', '').strip()
        if search_query:
            emails = emails.filter(
                Q(subject__icontains=search_query) |
                Q(message__icontains=search_query) |
                Q(to_email__icontains=search_query) |
                Q(user__username__icontains=search_query) |
                Q(cc__icontains=search_query) |
                Q(bcc__icontains=search_query)
            )

        # --- Filter by date range ---
        start_date = request.GET.get('start_date')
        end_date = request.GET.get('end_date')
        if start_date:
            emails = emails.filter(sent_at__date__gte=start_date)
        if end_date:
            emails = emails.filter(sent_at__date__lte=end_date)

    # Order by latest
    emails = emails.order_by('-sent_at')

    # --- Pagination ---
    paginator = Paginator(emails, 20) 
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    return render(request, 'helpdesk/sent_emails.html', {
        'page_obj': page_obj,
        'emails': page_obj.object_list,  # for compatibility with your loop
        'is_manager': is_helpdesk_manager(request.user),
        'is_superuser': request.user.is_superuser,
    })

@helpdesk_staff_member_required
def view_sent_email(request, email_id):
    if request.user.is_superuser:
        email = get_object_or_404(SentEmail, id=email_id)
    else:
        email = get_object_or_404(SentEmail, id=email_id, user=request.user)
    
    return render(request, 'helpdesk/view_sent_email.html', {'email': email, 'is_manager': is_helpdesk_manager(request.user)})

@helpdesk_staff_member_required
def forward_email(request, pk):
    email = get_object_or_404(SentEmail, pk=pk)

    if request.method == "POST":
        to_email = request.POST.get("to_email")
        cc = request.POST.get("cc")
        bcc = request.POST.get("bcc")
        message = request.POST.get("message")

        # Prevent multiple FWD:
        if not email.subject.startswith("FWD:"):
            subject = "FWD: " + email.subject
        else:
            subject = email.subject

        # User details
        full_name = request.user.get_full_name() or request.user.username
        designation = getattr(request.user.profile, "designation", "")
        phone = getattr(request.user.profile, "phone_number", "")

        # Signature
        signature_html = format_html("""
        <hr style="border:0;border-top:1px solid #ddd;margin:20px 0;">
        <div style="font-family:Segoe UI, sans-serif; font-size:14px; line-height:1.6; color:#333;">
            <strong>Thanking you,</strong><br><br>
            <strong>{full_name}</strong><br>
            <span style="color:#666;">{designation}</span><br>
            <span style="color:#666;">Phone: {phone}</span><br><br>

            <strong>P Mohan & Associates LLP</strong><br>
            Chartered Accountants<br><br>

            <strong>Tellicherry Office</strong><br>
            Office No. CS-1 | Jubilee Complex | Thalassery - 670101 | Kerala | India<br>
            Ph(O): +91 4902322832, 8891022832<br>
            <a href="mailto:info@pmallp.in">info@pmallp.in</a><br><br>

            <strong>Bangalore Office</strong><br>
            Office No.1098 | 2nd Floor | New Tippasandra - 560075 | Bangalore | India<br>
            Ph(O): +91 8029710457 | 7356837077<br>
            <a href="mailto:blrca@pmallp.in">blrca@pmallp.in</a>
        </div>
        """, full_name=full_name, designation=designation, phone=phone)

        # Convert message to HTML
        formatted_message = mark_safe(message.replace("\n", "<br>"))

        html_body = f"""
        <div style="font-family:Segoe UI, sans-serif; font-size:14px; line-height:1.6;">
            {formatted_message}
        </div>
        {signature_html}
        """

        # Email
        mail = EmailMultiAlternatives(
            subject=subject,
            body=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[to_email],
            cc=cc.split(",") if cc else [],
            bcc=bcc.split(",") if bcc else [],
        )

        mail.attach_alternative(html_body, "text/html")

        # Original attachments
        for att in email.attachments.all():
            mail.attach_file(att.file.path)

        # New attachments
        for f in request.FILES.getlist("attachments"):
            mail.attach(f.name, f.read(), f.content_type)

        mail.send()

        # Save forwarded email
        new_email = SentEmail.objects.create(
            user=request.user,
            to_email=to_email,
            cc=cc,
            bcc=bcc,
            subject=subject,
            message=message
        )

        for att in email.attachments.all():
            SentEmailAttachment.objects.create(email=new_email, file=att.file)

        for f in request.FILES.getlist("attachments"):
            SentEmailAttachment.objects.create(email=new_email, file=f)

        return redirect("helpdesk:sent_emails")

    return render(request, "helpdesk/forward_email.html", {"email": email})


@helpdesk_staff_member_required
def delete_sent_email(request, email_id):
    email = get_object_or_404(SentEmail, id=email_id, user=request.user)
    email.delete()
    messages.success(request, "Email deleted successfully.")
    return redirect('helpdesk:sent_emails')

@helpdesk_staff_member_required
def search_tickets(request):
    # Ensure user is authenticated and has settings
    huser = HelpdeskUser(request.user)
    
    # Get the search query
    query = request.GET.get('q')
    open_tickets = []
    closed_tickets = []

    if query:
        if request.user.is_superuser:
            # Superusers see all tickets
            open_tickets = Ticket.objects.filter(
                Q(title__icontains=query) | Q(description__icontains=query) | Q(submitter_email__icontains=query),
                status__in=[Ticket.OPEN_STATUS]  # Open tickets
            )
            closed_tickets = Ticket.objects.filter(
                Q(title__icontains=query) | Q(description__icontains=query) | Q(submitter_email__icontains=query),
                status__in=[Ticket.CLOSED_STATUS]  # Closed tickets
            )
        else:
            # Regular staff only see their assigned tickets
            open_tickets = Ticket.objects.filter(
                assigned_to=request.user,
                status__in=[Ticket.OPEN_STATUS]  # Adjust based on actual statuses
            ).filter(
                Q(title__icontains=query) | Q(description__icontains=query) | Q(submitter_email__icontains=query)
            )

            closed_tickets = Ticket.objects.filter(
                assigned_to=request.user,
                status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS]  # Ensure these are correct
            ).filter(
                Q(title__icontains=query) | Q(description__icontains=query) | Q(submitter_email__icontains=query)
            )

    context = {
        'open_tickets': open_tickets,
        'closed_tickets': closed_tickets,
        'total_matches': (len(open_tickets) + len(closed_tickets)) if query else 0,
        'search_query': query,
        'is_manager': request.user.groups.filter(name='Manager').exists(),
        'user': request.user,
    }
    
    return render(request, 'helpdesk/search_results.html', context)

@helpdesk_staff_member_required
def delete_ticket(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    # Capture the id and neighbour tickets BEFORE deleting:
    # Django sets the instance's pk to None after delete().
    deleted_id = ticket.id

    CLOSED_SET = [Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS]

    if ticket.status in CLOSED_SET:
        # The deleted ticket was closed/resolved: keep the user in the
        # closed/resolved pool redirect to the neighbouring ticket that is
        # also closed/resolved (never an open one).
        next_ticket = Ticket.objects.filter(
            id__gt=deleted_id, status__in=CLOSED_SET
        ).order_by('id').first()
        prev_ticket = Ticket.objects.filter(
            id__lt=deleted_id, status__in=CLOSED_SET
        ).order_by('-id').first()
    else:
        # The deleted ticket was open/active: stay in the active pool
        # redirect to the neighbouring ticket that is not closed/resolved.
        next_ticket = Ticket.objects.filter(id__gt=deleted_id).exclude(
            status__in=CLOSED_SET
        ).order_by('id').first()
        prev_ticket = Ticket.objects.filter(id__lt=deleted_id).exclude(
            status__in=CLOSED_SET
        ).order_by('-id').first()

    ticket.delete()

    # Honour a safe explicit redirect target (e.g. the page the user
    # deleted from, like the closed tickets list).
    next_url = request.POST.get('next') or request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts=None):
        return HttpResponseRedirect(next_url)

    # If next ticket exists, redirect to the next ticket's page
    if next_ticket:
        return redirect('helpdesk:view', ticket_id=next_ticket.id)
    # If no next ticket exists, but previous ticket does, redirect to the previous ticket's page
    elif prev_ticket:
        return redirect('helpdesk:view', ticket_id=prev_ticket.id)
    else:
        # If no next or previous ticket, redirect to the home page
        return redirect('helpdesk:dashboard')


@helpdesk_staff_member_required
def close_ticket(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    if ticket.status != Ticket.CLOSED_STATUS:
        if not ticket.can_be_resolved:
            messages.error(
                request,
                _("This ticket cannot be closed until the tickets it depends on are resolved.")
            )
            return redirect('helpdesk:view', ticket_id=ticket.id)

        update_ticket(
            request.user,
            ticket,
            title='',
            comment=_('Ticket closed.'),
            new_status=Ticket.CLOSED_STATUS,
            due_date=ticket.due_date,
            public=True,
        )
        messages.success(request, _('Ticket #%s has been closed.') % ticket.id)

    next_url = request.POST.get('next') or request.GET.get('next')
    if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts=None, require_https=request.is_secure()):
        return HttpResponseRedirect(next_url)

    return redirect('helpdesk:view', ticket_id=ticket.id)


@helpdesk_staff_member_required
def dashboard_delete(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    ticket.delete()
    
    return redirect('helpdesk:dashboard')

@helpdesk_staff_member_required
def unassigned_delete(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    ticket.delete()
    
    return redirect('helpdesk:unassigned_list')

# show archived tickets
@helpdesk_staff_member_required
def archived_ticket_list(request):
    archived_tickets = Ticket.objects.filter(is_archived=True)
    context = {
        'archived_tickets': archived_tickets,
        'is_manager': is_helpdesk_manager(request.user),
    }
    return render(request, 'helpdesk/archived_ticket_list.html', context)

archived_ticket_list = staff_member_required(archived_ticket_list)

@helpdesk_staff_member_required
def archived_mass_update(request):
    tickets = request.POST.getlist('ticket_id')
    action = request.POST.get('action', None)
    if not (tickets and action):
        return HttpResponseRedirect(reverse('helpdesk:archived_ticket_list'))

    for t in Ticket.objects.filter(id__in=tickets, is_archived=True):
        if action == 'unarchive':
            t.is_archived = False
            t.archived_date = None
            t.save()
        elif action == 'delete':
            t.delete()

    return HttpResponseRedirect(reverse('helpdesk:archived_ticket_list'))

archived_mass_update = staff_member_required(archived_mass_update)


# queue
@helpdesk_staff_member_required
def add_queue(request):
    if request.method == 'POST':
        form = QueueForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect('helpdesk:manage_queues')  # Redirect to a page showing all queues or any other relevant page
    else:
        form = QueueForm()
    
    return render(request, 'helpdesk/add_queue.html', {'form': form})

@helpdesk_staff_member_required
def delete_queue(request, queue_id):
    queue = get_object_or_404(Queue, id=queue_id)
    
    if request.method == 'POST':
        queue.delete()
        return redirect('helpdesk:manage_queues')  # Redirect after deletion
    
    return redirect('helpdesk:manage_queues')  # Redirect if not POST

@helpdesk_staff_member_required
def manage_queues(request):
    queues = Queue.objects.all()  # Fetch all queues from the database

    if request.method == 'POST':
        # Process form submission for adding or editing a queue
        form = QueueForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect(reverse('helpdesk:manage_queues'))
    else:
        form = QueueForm()

    return render(request, 'helpdesk/manage_queues.html', {'queues': queues, 'form': form})


@helpdesk_staff_member_required
def edit_queue(request, queue_id):
    queue = get_object_or_404(Queue, id=queue_id)

    if request.method == 'POST':
        form = QueueForm(request.POST, instance=queue)
        if form.is_valid():
            form.save()
            return redirect('helpdesk:manage_queues')
    else:
        form = QueueForm(instance=queue)

    return render(request, 'helpdesk/edit_queue.html', {'form': form, 'queue': queue})


@helpdesk_staff_member_required
def followup_edit(request, ticket_id, followup_id):
    """Edit followup options with an ability to change the ticket."""
    followup = get_object_or_404(FollowUp, id=followup_id)
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    if request.method == 'GET':
        form = EditFollowUpForm(initial={
            'title': escape(followup.title),
            'ticket': followup.ticket,
            'comment': escape(followup.comment),
            'public': followup.public,
            'new_status': followup.new_status,
            'time_spent': format_time_spent(followup.time_spent),
        })

        ticketcc_string = return_ticketccstring_and_show_subscribe(request.user, ticket)[0]

        return render(request, 'helpdesk/followup_edit.html', {
            'followup': followup,
            'ticket': ticket,
            'form': form,
            'ticketcc_string': ticketcc_string,
        })
    elif request.method == 'POST':
        form = EditFollowUpForm(request.POST)
        if form.is_valid():
            title = form.cleaned_data['title']
            _ticket = form.cleaned_data['ticket']
            comment = form.cleaned_data['comment']
            public = form.cleaned_data['public']
            new_status = form.cleaned_data['new_status']
            time_spent = form.cleaned_data['time_spent']
            # will save previous date
            old_date = followup.date
            new_followup = FollowUp(title=title, date=old_date, ticket=_ticket,
                                    comment=comment, public=public,
                                    new_status=new_status,
                                    time_spent=time_spent)
            # keep old user if one did exist before.
            if followup.user:
                new_followup.user = followup.user
            new_followup.save()
            # get list of old attachments & link them to new_followup
            attachments = FollowUpAttachment.objects.filter(followup=followup)
            for attachment in attachments:
                attachment.followup = new_followup
                attachment.save()
            # delete old followup
            followup.delete()
        return HttpResponseRedirect(reverse('helpdesk:view', args=[ticket.id]))

followup_edit = staff_member_required(followup_edit)


@helpdesk_staff_member_required
def followup_delete(request, ticket_id, followup_id):
    """followup delete for superuser"""

    ticket = get_object_or_404(Ticket, id=ticket_id)
    if not request.user.is_superuser:
        return HttpResponseRedirect(reverse('helpdesk:view', args=[ticket.id]))

    followup = get_object_or_404(FollowUp, id=followup_id)
    followup.delete()
    return HttpResponseRedirect(reverse('helpdesk:view', args=[ticket.id]))

followup_delete = staff_member_required(followup_delete)


@helpdesk_staff_member_required
def view_ticket(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    # Get the next unassigned ticket after this one
    active_tickets_all = Ticket.objects.select_related('queue').exclude(
        status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS]
    )
    unassigned_tickets_all = active_tickets_all.filter(assigned_to__isnull=True).order_by('-created')
    next_ticket = unassigned_tickets_all.filter(created__gt=ticket.created).order_by('created').first()

    # Handle ticket actions
    if 'take' in request.GET:
        update_ticket(
            request.user,
            ticket,
            owner=request.user.id
        )
        return return_to_ticket(request.user, helpdesk_settings, ticket)

    if 'subscribe' in request.GET:
        show_subscribe = return_ticketccstring_and_show_subscribe(request.user, ticket)[1]
        if show_subscribe:
            subscribe_to_ticket_updates(ticket, request.user)
            return HttpResponseRedirect(reverse('helpdesk:view', args=[ticket.id]))

    if 'close' in request.GET and ticket.status == Ticket.RESOLVED_STATUS:
        owner = ticket.assigned_to.id if ticket.assigned_to else 0
        update_ticket(
            request.user,
            ticket,
            owner=owner,
            comment=_('Accepted resolution and closed ticket'),
        )
        return return_to_ticket(request.user, helpdesk_settings, ticket)

    # Handle sending an email to the submitter with signature
    if 'sendmail' in request.GET and request.method == 'POST':
        custom_message = request.POST.get('custom_message', '').strip()
        cc_raw = request.POST.get('cc', '')
        bcc_raw = request.POST.get('bcc', '')
        attachments = request.FILES.getlist('attachments')

        # ?? Combine saved CCs with user-input CCs
        saved_ccs = []
        if ticket.cc_email:
            saved_ccs = [e.strip() for e in ticket.cc_email.split(',') if e.strip()]

        # From form input
        form_ccs = [e.strip() for e in cc_raw.split(',') if e.strip()]

        # Merge and remove duplicates
        cc_emails = list(set(saved_ccs + form_ccs))

        # Process BCCs from form input
        bcc_emails = [e.strip() for e in bcc_raw.split(',') if e.strip()]

        if custom_message and ticket.submitter_email:
            user = request.user
            profile = getattr(user, 'profile', None)

            name_prefix = f"{profile.name_prefix} " if profile and profile.name_prefix else ""
            full_name = f"{name_prefix}{user.get_full_name()}"
            phone = profile.phone_number if profile and profile.phone_number else "N/A"
            designation = profile.designation if profile and profile.designation else ""

            signature_html = format_html("""
                <hr>
                <div style="font-family:sans-serif;font-size:14px; line-height: 1.2rem;">
                Thanking you<br><br>
                {full_name}<br>
                {designation}<br>
                Phone : {phone}<br><br>
                <strong>P Mohan & Associates LLP</strong><br>
                <strong>Chartered Accountants</strong><br><br>
                <strong>Tellicherry Office</strong><br>
                Office No. CS-1 | Jubilee Complex | Thalassery - 670101 | Kannur | Kerala | India <br>
                Ph(O):+91 4902322832, 8891022832<br>
                <a href="mailto:info@pmallp.in">info@pmallp.in</a><br><br>
                <strong>Bangalore Office</strong><br>
                Office No.1098 | 2nd Floor, Near Poorna Pragna School | New Tippasandra - 560075 | Bangalore | Karnataka | India <br>
                Ph(O): +91 8029710457 | 7356837077<br>
                <a href="mailto:blrca@pmallp.in">blrca@pmallp.in</a>
                </div>
            """, full_name=full_name,designation=designation, phone=phone)

            escaped_message = escape(custom_message).replace('\n', '<br>')
            formatted_message = format_html(
                "<p style='font-family:sans-serif;font-size:15px;'><strong>Ticket #{}: {}</strong></p>"
                "<p style='font-family:sans-serif;font-size:15px;'>{}</p>{}",
                ticket.id,
                ticket.title,
                mark_safe(escaped_message),
                signature_html
            )

            subject = _("{}").format(ticket.title)
            recipient_email = ticket.submitter_email

            email = EmailMessage(
                subject=subject,
                body=formatted_message,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[recipient_email],
                cc=cc_emails,   # ? include saved + form CCs
                bcc=bcc_emails,
            )
            email.content_subtype = "html"


            # Attach uploaded files to email
            for file in attachments:
                email.attach(file.name, file.read(), file.content_type)
                file.seek(0)

            email.send()

            # Save sent email record
            sent_email = SentEmail.objects.create(
                user=user,
                to_email=recipient_email,
                cc=", ".join(cc_emails),
                bcc=", ".join(bcc_emails),
                subject=subject,
                message=custom_message
            )

            # Save attachments
            for file in attachments:
                SentEmailAttachment.objects.create(
                    email=sent_email,
                    file=file
                )

            messages.success(request, _("An email has been sent to the submitter."))
        else:
            messages.warning(request, _("Custom message cannot be empty or submitter email is missing."))

        return HttpResponseRedirect(reverse('helpdesk:view', args=[ticket.id]))

    # Safely get the "Manager" group
    manager_group = Group.objects.filter(name="Manager").first()

    if manager_group:
        users = User.objects.filter(
            Q(is_active=True) & (
                Q(is_staff=True) | Q(groups=manager_group)
            ) & (
                Q(is_superuser=False) | Q(groups=manager_group)
            )
        ).order_by(User.USERNAME_FIELD).distinct()
    else:
        # Fallback: no manager group, include only staff & non-superusers
        users = User.objects.filter(
            is_active=True, is_staff=True, is_superuser=False
        ).order_by(User.USERNAME_FIELD)

    # Set up queues and forms
    queues = HelpdeskUser(request.user).get_queues()
    queue_choices = _get_queue_choices(queues)
    form = TicketForm(initial={'due_date': ticket.due_date}, queue_choices=queue_choices)

    ticketcc_string, show_subscribe = return_ticketccstring_and_show_subscribe(request.user, ticket)

    # Submitter profile URL for admin
    submitter_userprofile = ticket.get_submitter_userprofile()
    if submitter_userprofile is not None:
        content_type = ContentType.objects.get_for_model(submitter_userprofile)
        submitter_userprofile_url = reverse(
            'admin:{app}_{model}_change'.format(
                app=content_type.app_label, model=content_type.model
            ),
            kwargs={'object_id': submitter_userprofile.id}
        )
    else:
        submitter_userprofile_url = None

    # Handle checklist creation
    checklist_form = CreateChecklistForm(request.POST or None)
    if checklist_form.is_valid():
        checklist = checklist_form.save(commit=False)
        checklist.ticket = ticket
        checklist.save()

        checklist_template = checklist_form.cleaned_data.get('checklist_template')
        if checklist_template:
            checklist.create_tasks_from_template(checklist_template)

        return redirect('helpdesk:edit_ticket_checklist', ticket.id, checklist.id)

    # List open ticket dependencies first
    dependencies = ticket.ticketdependency.annotate(
        rank=Case(
            When(depends_on__status__in=Ticket.OPEN_STATUSES, then=1),
            default=2
        )
    ).order_by('rank')

    return render(request, 'helpdesk/ticket.html', {
        'ticket': ticket,
        'dependencies': dependencies,
        'submitter_userprofile_url': submitter_userprofile_url,
        'form': form,
        'active_users': users,
        'priorities': Ticket.PRIORITY_CHOICES,
        'queues': queue_choices,
        'preset_replies': PreSetReply.objects.filter(
            Q(queues=ticket.queue) | Q(queues__isnull=True)),
        'ticketcc_string': ticketcc_string,
        'SHOW_SUBSCRIBE': show_subscribe,
        'checklist_form': checklist_form,
        'is_manager': is_helpdesk_manager(request.user),
        'next_ticket': next_ticket,
    })


@helpdesk_staff_member_required
def edit_ticket_checklist(request, ticket_id, checklist_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)
    checklist = get_object_or_404(ticket.checklists.all(), id=checklist_id)

    form = ChecklistForm(request.POST or None, instance=checklist)
    TaskFormSet = inlineformset_factory(
        Checklist,
        ChecklistTask,
        formset=FormControlDeleteFormSet,
        fields=['description', 'position'],
        widgets={
            'position': HiddenInput(),
            'description': TextInput(attrs={'class': 'form-control'}),
        },
        can_delete=True,
        extra=0
    )
    formset = TaskFormSet(request.POST or None, instance=checklist)
    if form.is_valid() and formset.is_valid():
        form.save()
        formset.save()
        return redirect(ticket)

    return render(request, 'helpdesk/checklist_form.html', {
        'ticket': ticket,
        'checklist': checklist,
        'form': form,
        'formset': formset,
        'is_manager': is_helpdesk_manager(request.user),
    })


@helpdesk_staff_member_required
def delete_ticket_checklist(request, ticket_id, checklist_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)
    checklist = get_object_or_404(ticket.checklists.all(), id=checklist_id)

    if request.method == 'POST':
        checklist.delete()
        return redirect(ticket)

    return render(request, 'helpdesk/checklist_confirm_delete.html', {
        'ticket': ticket,
        'checklist': checklist,
    })


def get_ticket_from_request_with_authorisation(
    request: WSGIRequest,
    ticket_id: str,
    public: bool
) -> Ticket:
    """Gets a ticket from the public status and if the user is authenticated and
    has permissions to update tickets

    Raises:
        Http404 when the ticket can not be found or the user lacks permission

    """
    if not (public or (
            request.user.is_authenticated and
            request.user.is_active and (
                is_helpdesk_staff(request.user) or
                helpdesk_settings.HELPDESK_ALLOW_NON_STAFF_TICKET_UPDATE))):

        try:
            return Ticket.objects.get(
                id=ticket_id,
                submitter_email__iexact=request.POST.get('mail'),
                secret_key__iexact=request.POST.get('key')
            )
        except (Ticket.DoesNotExist, ValueError):
            raise PermissionDenied()

    return get_object_or_404(Ticket, id=ticket_id)


def get_due_date_from_request_or_ticket(
    request: WSGIRequest,
    ticket: Ticket
) -> typing.Optional[datetime.date]:
    """Tries to locate the due date for a ticket from the `request.POST`
    'due_date' parameter or the `due_date_*` paramaters.
    """
    due_date = request.POST.get('due_date', None) or None

    if due_date is not None:
        parsed_date = parse_datetime(due_date) or datetime.combine(parse_date(due_date), time())
        due_date = make_aware(parsed_date)
    else:
        due_date_year = int(request.POST.get('due_date_year', 0))
        due_date_month = int(request.POST.get('due_date_month', 0))
        due_date_day = int(request.POST.get('due_date_day', 0))
        # old way, probably deprecated?
        if not (due_date_year and due_date_month and due_date_day):
            due_date = ticket.due_date
        else:
            # NOTE: must be an easier way to create a new date than doing it
            # this way?
            if ticket.due_date:
                due_date = ticket.due_date
            else:
                due_date = timezone.now()
                due_date = due_date.replace(
                    due_date_year, due_date_month, due_date_day)
    return due_date


def get_time_spent_from_request(request: WSGIRequest) -> typing.Optional[timedelta]:
    if request.POST.get("time_spent"):
        (hours, minutes) = [int(f)
                            for f in request.POST.get("time_spent").split(":")]
        return timedelta(hours=hours, minutes=minutes)
    return None



def update_ticket_view(request, ticket_id, public=False):
    try:
        ticket = get_ticket_from_request_with_authorisation(request, ticket_id, public)
    except PermissionDenied:
        return redirect_to_login(request.path, 'helpdesk:login')

    # Safe return target carried from the page the ticket was opened from
    # (e.g. the unassigned list with its page number and filters).
    next_url = None
    if request.method == 'POST':
        next_url = request.POST.get('next') or None
    else:
        next_url = request.GET.get('next') or None
    if next_url and not url_has_allowed_host_and_scheme(
            next_url, allowed_hosts=None, require_https=request.is_secure()):
        next_url = None

    comment = request.POST.get('comment', '')
    new_status = int(request.POST.get('new_status', ticket.status))
    title = request.POST.get('title', '')
    owner = int(request.POST.get('owner', -1))
    priority = int(request.POST.get('priority', ticket.priority))
    queue = int(request.POST.get('queue', ticket.queue.id))

    # Check if a change happened on checklists
    new_checklists = {}
    changes_in_checklists = False
    for checklist in ticket.checklists.all():
        old_completed = set(checklist.tasks.completed().values_list('id', flat=True))
        new_checklist = set(map(int, request.POST.getlist(f'checklist-{checklist.id}', [])))
        new_checklists[checklist.id] = new_checklist
        if new_checklist != old_completed:
            changes_in_checklists = True

    time_spent = get_time_spent_from_request(request)
    due_date = get_due_date_from_request_or_ticket(request, ticket)

    no_changes = all([
        not request.FILES,
        not comment,
        not changes_in_checklists,
        new_status == ticket.status,
        title == ticket.title,
        priority == int(ticket.priority),
        queue == int(ticket.queue.id),
        due_date == ticket.due_date,
        (owner == -1) or (not owner and not ticket.assigned_to) or
        (owner and User.objects.get(id=owner) == ticket.assigned_to),
    ])
    if no_changes:
        previous = get_previous_ticket_if_closed(request.user, ticket, next_url)
        if previous:
            return return_to_ticket(request.user, helpdesk_settings, previous, next_url)
        return return_to_ticket(request.user, helpdesk_settings, ticket, next_url)

    # Remember whether the ticket was still waiting to be picked up, so we
    # can send the picker on to the next unassigned ticket below.
    was_unassigned = ticket.assigned_to_id is None

    # Update the ticket with other changes
    update_ticket(
        request.user,
        ticket,
        title=title,
        comment=comment,
        files=request.FILES.getlist('attachment'),
        public=request.POST.get('public', False),
        owner=owner,
        priority=priority,
        queue=queue,
        new_status=new_status,
        time_spent=time_spent,
        due_date=due_date,
        new_checklists=new_checklists,
    )

    # Re-read from the database so we see the status the update just wrote.
    ticket.refresh_from_db()
    previous = get_previous_ticket_if_closed(request.user, ticket, next_url)
    if previous:
        return return_to_ticket(request.user, helpdesk_settings, previous, next_url)

    # Picking up an unassigned ticket sends the staff member on to the next
    # unassigned ticket (by ticket number) so the queue can be worked through
    # without going back to the list each time. Deliberately takes precedence
    # over an explicit `next` target.
    if was_unassigned and ticket.assigned_to_id:
        next_unassigned = get_next_unassigned_ticket(request.user, ticket)
        if next_unassigned:
            return return_to_ticket(
                request.user, helpdesk_settings, next_unassigned)

    return return_to_ticket(request.user, helpdesk_settings, ticket, next_url)


def get_next_unassigned_ticket(user, ticket):
    """Return the next ticket to pick up after `ticket` has just been
    assigned: the nearest still-unassigned, active ticket with a lower ticket
    number (the order the unassigned list shows, newest first), wrapping
    around to the most recent unassigned ticket when none remain below.
    Returns None when there is nothing left to pick up.
    """
    if not is_helpdesk_staff(user):
        return None

    unassigned = Ticket.objects.filter(
        assigned_to__isnull=True,
        is_archived=False,
        queue__in=HelpdeskUser(user).get_queues(),
    ).exclude(
        status__in=(Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS)
    )

    next_ticket = unassigned.filter(id__lt=ticket.id).order_by('-id').first()
    if next_ticket:
        return next_ticket
    return unassigned.order_by('-id').first()


def get_previous_ticket_if_closed(user, ticket, next_url=None):
    """Return the nearest preceding open ticket when `ticket` is closed or
    resolved, so a staff member working through a queue steps on to the next
    ticket to handle instead of lingering on one they just finished.

    Returns None (caller falls back to the ticket itself) when the ticket is
    not closed/resolved, when there is no earlier ticket to go to, or when the
    ticket was opened from a specific "next" target such as the unassigned
    list - in that case the caller's return target wins.
    """
    if next_url:
        return None

    if ticket.status not in (Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS):
        return None

    if not is_helpdesk_staff(user):
        return None

    huser = HelpdeskUser(user)
    # Nearest ticket by id below the current one, in a queue this user may
    # access, still open, and not archived.
    return Ticket.objects.filter(
        id__lt=ticket.id,
        queue__in=huser.get_queues(),
        is_archived=False,
    ).exclude(
        status__in=(Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS)
    ).order_by('-id').first()


def return_to_ticket(user, helpdesk_settings, ticket, next_url=None):
    """Helper function for update_ticket"""

    # Honour an explicitly passed, safe return target (e.g. the unassigned
    # list page the ticket was opened from) before falling back to the
    # ticket page itself.
    if next_url:
        return HttpResponseRedirect(next_url)

    if is_helpdesk_staff(user):
        return HttpResponseRedirect(ticket.get_absolute_url())
    else:
        return HttpResponseRedirect(ticket.ticket_url)


@helpdesk_staff_member_required
def mass_update(request):
    tickets = request.POST.getlist('ticket_id')
    action = request.POST.get('action', None)
    if not (tickets and action):
        return HttpResponseRedirect(reverse('helpdesk:list'))

    # Define the user for assignment actions
    if action.startswith('assign_'):
        parts = action.split('_')
        user = User.objects.get(id=parts[1])
        action = 'assign'
    elif action == 'take':
        user = request.user
        action = 'assign'
    elif action == 'merge':
        # Redirect to the Merge View with selected tickets id in the GET request
        return redirect(
            reverse('helpdesk:merge_tickets') + '?' +
            '&'.join(['tickets=%s' % ticket_id for ticket_id in tickets])
        )

    huser = HelpdeskUser(request.user)
    for t in Ticket.objects.filter(id__in=tickets):
        if not huser.can_access_queue(t.queue):
            continue

        if action == 'assign' and t.assigned_to != user:
            t.assigned_to = user
            t.save()
        elif action == 'unassign' and t.assigned_to is not None:
            t.assigned_to = None
            t.save()
        elif action == 'close' and t.status != Ticket.CLOSED_STATUS:
            t.status = Ticket.CLOSED_STATUS
            t.save()
        elif action == 'close_public' and t.status != Ticket.CLOSED_STATUS:
            t.status = Ticket.CLOSED_STATUS
            t.save()

        elif action == 'delete':
            t.delete()
        
        # archive action and add date
        elif action == 'archive':
            if not t.is_archived:
                t.is_archived = True
                t.archived_date = timezone.now()  # Set the archived date
                t.save()

    return HttpResponseRedirect(reverse('helpdesk:list'))

mass_update = staff_member_required(mass_update)


# Prepare ticket attributes which will be displayed in the table to choose
# which value to keep when merging
TICKET_ATTRIBUTES = (
    ('created', _('Created date')),
    ('due_date', _('Due on')),
    ('get_status_display', _('Status')),
    ('submitter_email', _('Submitter email')),
    ('assigned_to', _('Owner')),
    ('description', _('Description')),
    ('resolution', _('Resolution')),
)


def merge_ticket_values(
        request: WSGIRequest,
        tickets: typing.List[Ticket],
        custom_fields
) -> None:
    for ticket in tickets:
        ticket.values = {}
        # Prepare the value for each attributes of this ticket
        for attribute, __ in TICKET_ATTRIBUTES:
            value = getattr(ticket, attribute, TicketCustomFieldValue.default_value)
            # Check if attr is a get_FIELD_display
            if attribute.startswith('get_') and attribute.endswith('_display'):
                # Hack to call methods like get_FIELD_display()
                value = getattr(ticket, attribute, TicketCustomFieldValue.default_value)()
            ticket.values[attribute] = {
                'value': value,
                'checked': str(ticket.id) == request.POST.get(attribute)
            }
        # Prepare the value for each custom fields of this ticket
        for custom_field in custom_fields:
            try:
                value = ticket.ticketcustomfieldvalue_set.get(
                    field=custom_field).value
            except (TicketCustomFieldValue.DoesNotExist, ValueError):
                value = TicketCustomFieldValue.default_value
            ticket.values[custom_field.name] = {
                'value': value,
                'checked': str(ticket.id) == request.POST.get(custom_field.name)
            }


def redirect_from_chosen_ticket(
    request,
    chosen_ticket,
    tickets,
    custom_fields
) -> HttpResponseRedirect:
    # Save ticket fields values
    for attribute, __ in TICKET_ATTRIBUTES:
        id_for_attribute = request.POST.get(attribute)
        if id_for_attribute != chosen_ticket.id:
            try:
                selected_ticket = tickets.get(id=id_for_attribute)
            except (Ticket.DoesNotExist, ValueError):
                continue

            # Check if attr is a get_FIELD_display
            if attribute.startswith('get_') and attribute.endswith('_display'):
                # Keep only the FIELD part
                attribute = attribute[4:-8]
            # Get value from selected ticket and then save it on
            # the chosen ticket
            value = getattr(selected_ticket, attribute)
            setattr(chosen_ticket, attribute, value)
    # Save custom fields values
    for custom_field in custom_fields:
        id_for_custom_field = request.POST.get(custom_field.name)
        if id_for_custom_field != chosen_ticket.id:
            try:
                selected_ticket = tickets.get(
                    id=id_for_custom_field)
            except (Ticket.DoesNotExist, ValueError):
                continue

            # Check if the value for this ticket custom field
            # exists
            try:
                value = selected_ticket.ticketcustomfieldvalue_set.get(
                    field=custom_field).value
            except TicketCustomFieldValue.DoesNotExist:
                continue

            # Create the custom field value or update it with the
            # value from the selected ticket
            custom_field_value, created = chosen_ticket.ticketcustomfieldvalue_set.get_or_create(
                field=custom_field,
                defaults={'value': value}
            )
            if not created:
                custom_field_value.value = value
                custom_field_value.save(update_fields=['value'])
    # Save changes
    chosen_ticket.save()

    # For other tickets, save the link to the ticket in which they have been merged to
    # and set status to DUPLICATE
    for ticket in tickets.exclude(id=chosen_ticket.id):
        ticket.merged_to = chosen_ticket
        ticket.status = Ticket.DUPLICATE_STATUS
        ticket.save()

        # Add submitter_email, assigned_to email and ticketcc to
        # chosen ticket if necessary
        chosen_ticket.add_email_to_ticketcc_if_not_in(
            email=ticket.submitter_email)
        if ticket.assigned_to and ticket.assigned_to.email:
            chosen_ticket.add_email_to_ticketcc_if_not_in(
                email=ticket.assigned_to.email)
        for ticketcc in ticket.ticketcc_set.all():
            chosen_ticket.add_email_to_ticketcc_if_not_in(
                ticketcc=ticketcc)
    return redirect(chosen_ticket)

def check_redirect_on_user_query(request, huser):
    """If the user is coming from the header/navigation search box, lets' first
    look at their query to see if they have entered a valid ticket number. If
    they have, just redirect to that ticket number. Otherwise, we treat it as
    a keyword search.
    """
    if request.GET.get('search_type', None) == 'header':
        query = request.GET.get('q')
        filter_ = None
        if query.find('-') > 0:
            try:
                queue, id_ = Ticket.queue_and_id_from_query(query)
                id_ = int(id_)
            except ValueError:
                pass
            else:
                filter_ = {'queue__slug': queue, 'id': id_}
        else:
            try:
                query = int(query)
            except ValueError:
                pass
            else:
                filter_ = {'id': int(query)}

        if filter_:
            try:
                ticket = huser.get_tickets_in_queues().get(**filter_)
                return HttpResponseRedirect(ticket.staff_url)
            except Ticket.DoesNotExist:
                # Go on to standard keyword searching
                pass
    return None


@helpdesk_staff_member_required
def ticket_list(request):
    context = {'is_manager': is_helpdesk_manager(request.user)}

    huser = HelpdeskUser(request.user)

    # Initialize query parameters
    query_params = {
        'filtering': {},
        'filtering_or': {},
        'sorting': None,
        'sortreverse': False,
        'search_string': '',
    }
    default_query_params = {
        'filtering': {
            'status__in': [1, 2, 3, 4],
            'is_archived': False,
        },
        'filtering_or': {},  # Ensure filtering_or is initialized
        'sorting': 'created',
        'search_string': '',
        'sortreverse': False,
    }

    # Handle potential redirect based on user query
    redirect = check_redirect_on_user_query(request, huser)
    if redirect:
        return redirect

    try:
        saved_query, query_params = load_saved_query(request, query_params)
    except QueryLoadError:
        return HttpResponseRedirect(reverse('helpdesk:list'))

    # Load default or user-specific query parameters
    if saved_query:
        pass
    elif not {'queue', 'assigned_to', 'status', 'q', 'sort', 'sortreverse', 'date_from', 'date_to'}.intersection(request.GET):
        query_params = deepcopy(default_query_params)
    else:
        # Handle individual filters
        if request.GET.getlist('queue'):
            query_params['filtering']['queue__id__in'] = [int(q) for q in request.GET.getlist('queue')]

        if request.GET.getlist('assigned_to'):
            assigned_to_list = request.GET.getlist('assigned_to')
            try:
                assigned_to_ids = [int(u) for u in assigned_to_list]
                if -1 in assigned_to_ids:  # Handle "Unassigned"
                    query_params['filtering_or']['assigned_to__isnull'] = True
                    assigned_to_ids.remove(-1)
                if assigned_to_ids:
                    query_params['filtering']['assigned_to__id__in'] = assigned_to_ids
            except ValueError:
                pass

        if request.GET.getlist('status'):
            query_params['filtering']['status__in'] = [int(s) for s in request.GET.getlist('status')]

        date_from = request.GET.get('date_from')
        if date_from:
            query_params['filtering']['created__gte'] = date_from

        date_to = request.GET.get('date_to')
        if date_to:
            query_params['filtering']['created__lte'] = date_to

        q = request.GET.get('q', '')
        context['query'] = q
        query_params['search_string'] = q

        sort = request.GET.get('sort', None)
        if sort not in ('status', 'assigned_to', 'created', 'title', 'queue', 'priority'):
            sort = 'created'
        query_params['sorting'] = sort

        sortreverse = request.GET.get('sortreverse', None)
        query_params['sortreverse'] = sortreverse

    # Encode query params for saving or sharing
    urlsafe_query = query_to_base64(query_params)

    # Load user-saved queries
    user_saved_queries = SavedSearch.objects.filter(
        Q(user=request.user) | Q(shared__exact=True)
    )

    search_message = ''
    if query_params['search_string'] and settings.DATABASES['default']['ENGINE'].endswith('sqlite'):
        search_message = _(
            '<p><strong>Note:</strong> Your keyword search is case sensitive '
            'because of your database. This means the search will <strong>not</strong> '
            'be accurate.'
        )

    # Handle POST actions (e.g., archiving tickets)
    if request.method == 'POST':
        action = request.POST.get('action')
        selected_tickets_ids = request.POST.getlist('selected_tickets')

        if action == 'archive':
            Ticket.objects.filter(id__in=selected_tickets_ids).update(is_archived=True)

    # Query tickets
    tickets = Ticket.objects.filter(is_archived=False)

    # Apply filters
    if query_params['filtering_or']:
        tickets = tickets.filter(
            Q(**query_params['filtering']) |
            Q(**query_params['filtering_or'])
        )
    else:
        tickets = tickets.filter(**query_params['filtering'])

    # Apply keyword search
    if query_params['search_string']:
        tickets = tickets.filter(
            Q(title__icontains=query_params['search_string']) |
            Q(description__icontains=query_params['search_string'])
        )

    # Apply sorting
    if query_params['sorting']:
        tickets = tickets.order_by(f"{'-' if query_params['sortreverse'] else ''}{query_params['sorting']}")

    active_assignees = Ticket.objects.exclude(assigned_to__isnull=True).values_list('assigned_to', flat=True).distinct()

    # Counts for the header badge: how many tickets match the filters that
    # were actually applied, versus the unfiltered total, so the page can
    # say "789 of 1200 ticket(s)" while a filter is narrowing the list.
    filtered_ticket_count = tickets.count()
    total_ticket_count = Ticket.objects.filter(is_archived=False).count()

    return render(request, 'helpdesk/ticket_list.html', dict(
        context,
        tickets=tickets,
        filtered_ticket_count=filtered_ticket_count,
        total_ticket_count=total_ticket_count,
        filters_active=filtered_ticket_count != total_ticket_count,
        default_tickets_per_page=request.user.usersettings_helpdesk.tickets_per_page,
        user_choices=User.objects.filter(id__in=active_assignees).order_by('first_name', 'last_name'),
        queue_choices=huser.get_queues(),
        status_choices=Ticket.STATUS_CHOICES,
        urlsafe_query=urlsafe_query,
        user_saved_queries=user_saved_queries,
        query_params=query_params,
        from_saved_query=saved_query is not None,
        saved_query=saved_query,
        search_message=search_message,
        helpdesk_settings=helpdesk_settings,
    ))

ticket_list = staff_member_required(ticket_list)
class QueryLoadError(Exception):
    pass

def load_saved_query(request, query_params=None):
    saved_query = None

    if request.GET.get('saved_query', None):
        try:
            saved_query = SavedSearch.objects.get(
                Q(pk=request.GET.get('saved_query')) & (
                    Q(shared=True) | Q(user=request.user))
            )
        except (SavedSearch.DoesNotExist, ValueError):
            raise QueryLoadError()

        try:
            # we get a string like: b'stuff'
            # so leave of the first two chars (b') and last (')
            if saved_query.query.startswith('b\''):
                b64query = saved_query.query[2:-1]
            else:
                b64query = saved_query.query
            query_params = query_from_base64(b64query)
        except json.JSONDecodeError:
            raise QueryLoadError()
    return saved_query, query_params


@helpdesk_staff_member_required
@api_view(['GET'])
def datatables_ticket_list(request, query):
    """
    Datatable on ticket_list.html uses this view from to get objects to display
    on the table. query_tickets_by_args is at lib.py, DatatablesTicketSerializer is in
    serializers.py. The serializers and this view use django-rest_framework methods
    """
    query = Query(HelpdeskUser(request.user), base64query=query)
    result = query.get_datatables_context(**request.query_params)
    return JsonResponse(result, status=status.HTTP_200_OK)


@helpdesk_staff_member_required
@api_view(['GET'])
def timeline_ticket_list(request, query):
    query = Query(HelpdeskUser(request.user), base64query=query)
    return JsonResponse(query.get_timeline_context(), status=status.HTTP_200_OK)


@helpdesk_staff_member_required
def edit_ticket(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    form = EditTicketForm(request.POST or None, instance=ticket)
    if form.is_valid():
        ticket = form.save()
        return redirect(ticket)

    return render(request, 'helpdesk/edit_ticket.html', {'form': form, 'ticket': ticket, 'errors': form.errors})


edit_ticket = staff_member_required(edit_ticket)


class CreateTicketView(MustBeStaffMixin, abstract_views.AbstractCreateTicketMixin, FormView):
    template_name = 'helpdesk/create_ticket.html'
    form_class = TicketForm

    def get_initial(self):
        initial_data = super().get_initial()
        return initial_data

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        queues = HelpdeskUser(self.request.user).get_queues()
        kwargs["queue_choices"] = _get_queue_choices(queues)
        return kwargs

    def form_valid(self, form):
        self.ticket = form.save(
            user=self.request.user if self.request.user.is_authenticated else None)
        return super().form_valid(form)
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_manager'] = is_helpdesk_manager(self.request.user)
        return context

    def get_success_url(self):
        request = self.request
        if HelpdeskUser(request.user).can_access_queue(self.ticket.queue):
            # return self.ticket.get_absolute_url()
            return reverse('helpdesk:dashboard')
        else:
            return reverse('helpdesk:dashboard')


@helpdesk_staff_member_required
def raw_details(request, type_):
    # TODO: This currently only supports spewing out 'PreSetReply' objects,
    # in the future it needs to be expanded to include other items. All it
    # does is return a plain-text representation of an object.

    if type_ not in ('preset',):
        raise Http404

    if type_ == 'preset' and request.GET.get('id', False):
        try:
            preset = PreSetReply.objects.get(id=request.GET.get('id'))
            return HttpResponse(preset.body)
        except PreSetReply.DoesNotExist:
            raise Http404

    raise Http404


raw_details = staff_member_required(raw_details)


@helpdesk_staff_member_required
def report_index(request):
    number_tickets = Ticket.objects.all().count()
    saved_query = request.GET.get('saved_query', None)

    # A single grouped query returns the global status counts,
    # instead of one COUNT() per status.
    status_counts = {
        row['status']: row['n']
        for row in Ticket.objects.values('status').annotate(n=Count('id'))
    }
    closed_ticket_count = status_counts.get(Ticket.CLOSED_STATUS, 0)
    # "Open" on this page must mean genuinely active work: open + reopened
    # only. The old `total - closed` arithmetic folded resolved tickets (and
    # any other non-closed status) into the open figure.
    open_ticket_count = (
        status_counts.get(Ticket.OPEN_STATUS, 0)
        + status_counts.get(Ticket.REOPENED_STATUS, 0)
    )
    resolved_ticket_count = status_counts.get(Ticket.RESOLVED_STATUS, 0)
    # unassigned_ticket_count = Ticket.objects.filter(assigned_to__isnull=True).count()

    active_tickets = Ticket.objects.select_related('queue').exclude(
        status__in=[Ticket.CLOSED_STATUS, Ticket.RESOLVED_STATUS],
    )

    unassigned_ticket_count = active_tickets.filter(assigned_to__isnull=True).count()

    user_queues = HelpdeskUser(request.user).get_queues()
    Tickets = Ticket.objects.filter(queue__in=user_queues)
    basic_ticket_stats = calc_basic_ticket_stats(Tickets)

    # The following query builds a grid of queues & ticket statuses,
    # to be displayed to the user. EG:
    #          Open  Resolved
    # Queue 1    10     4
    # Queue 2     4    12
    Queues = user_queues if user_queues else Queue.objects.all()

    # Compute the queue grid with two grouped queries rather than
    # looping over queues: queue.ticket_set.count() per status, plus
    # the Queue.time_spent property which sums the time_spent of
    # every ticket's followups (one query per ticket).
    queue_rows = {
        row['queue_id']: row
        for row in Ticket.objects.values('queue_id').annotate(
            open=Count('id', filter=Q(status__in=[Ticket.OPEN_STATUS, Ticket.REOPENED_STATUS])),
            resolved=Count('id', filter=Q(status=Ticket.RESOLVED_STATUS)),
            closed=Count('id', filter=Q(status=Ticket.CLOSED_STATUS)),
        )
    }
    time_spent_by_queue = {
        row['ticket__queue_id']: row['total_time']
        for row in FollowUp.objects.values('ticket__queue_id').annotate(total_time=Sum('time_spent'))
    }

    dash_tickets = []
    for queue in Queues:
        row = queue_rows.get(queue.id, {})
        dash_ticket = {
            'queue': queue.id,
            'name': queue.title,
            'open': row.get('open', 0),
            'resolved': row.get('resolved', 0),
            'closed': row.get('closed', 0),
            'time_spent': format_time_spent(time_spent_by_queue.get(queue.id)),
            'dedicated_time': format_time_spent(queue.dedicated_time)
        }
        dash_tickets.append(dash_ticket)

    return render(request, 'helpdesk/report_index.html', {
        'number_tickets': number_tickets,
        'saved_query': saved_query,
        'basic_ticket_stats': basic_ticket_stats,
        'dash_tickets': dash_tickets,
        'closed_ticket_count': closed_ticket_count,
        'open_ticket_count': open_ticket_count,
        'resolved_ticket_count': resolved_ticket_count,
        'unassigned_ticket_count': unassigned_ticket_count,
    })


report_index = staff_member_required(report_index)


def get_report_queryset_or_redirect(request, report):
    if Ticket.objects.all().count() == 0 or report not in (
        "queuemonth",
        "usermonth",
        "queuestatus",
        "queuepriority",
        "userstatus",
        "userpriority",
        "userqueue",
        "useropen",
        "daysuntilticketclosedbymonth"
    ):
        return None, None, None, HttpResponseRedirect(reverse("helpdesk:report_index"))

    report_queryset = Ticket.objects.all().select_related().filter(
        queue__in=HelpdeskUser(request.user).get_queues()
    )

    try:
        saved_query, query_params = load_saved_query(request)
    except QueryLoadError:
        return None, None, None, HttpResponseRedirect(reverse('helpdesk:report_index'))
    return report_queryset, query_params, saved_query, None


def get_report_table_and_totals(header1, summarytable, possible_options):
    table = []
    totals = {}
    for item in header1:
        data = []
        for hdr in possible_options:
            if hdr not in totals.keys():
                totals[hdr] = summarytable[item, hdr]
            else:
                totals[hdr] += summarytable[item, hdr]
            data.append(summarytable[item, hdr])
        table.append([item] + data)
    return table, totals


def update_summary_tables(report_queryset, report, summarytable, summarytable2):
    """Build the report grids from compact field tuples instead of full
    Ticket instances: one query fetches only the columns the report needs,
    and display strings (queue titles, user names, status/priority labels)
    come from in-memory maps rather than per-row model property or
    database access.
    """
    status_display = {status: str(label) for status, label in Ticket.STATUS_CHOICES}
    priority_display = {
        priority: str(label).title() for priority, label in Ticket.PRIORITY_CHOICES
    }
    queue_titles = dict(Queue.objects.values_list('id', 'title'))

    assigned_names = {}
    if report.startswith('user'):
        # Same logic as Ticket.get_assigned_to: full name if set,
        # otherwise the username; 'Unassigned' when nobody is assigned.
        assigned_names = {
            user_id: (("%s %s" % (first_name, last_name)).strip() or username)
            for user_id, first_name, last_name, username
            in get_user_model().objects.values_list(
                'id', 'first_name', 'last_name', 'username')
        }
        assigned_names[None] = _('Unassigned')

    if report == 'userpriority':
        fields = ('assigned_to_id', 'priority')
    elif report == 'userqueue':
        fields = ('assigned_to_id', 'queue_id')
    elif report == 'userstatus':
        fields = ('assigned_to_id', 'status')
    elif report == 'usermonth':
        fields = ('assigned_to_id', 'created')
    elif report == 'useropen':
        # Only currently open (unresolved) tickets count towards
        # this report.
        report_queryset = report_queryset.filter(
            status__in=Ticket.OPEN_STATUSES)
        fields = ('assigned_to_id',)
    elif report == 'queuepriority':
        fields = ('queue_id', 'priority')
    elif report == 'queuestatus':
        fields = ('queue_id', 'status')
    elif report == 'queuemonth':
        fields = ('queue_id', 'created')
    elif report == 'daysuntilticketclosedbymonth':
        fields = ('queue_id', 'created', 'modified')
    else:
        raise ValueError(f'report "{report}" is unrecognized.')

    metric3 = False
    for row in report_queryset.values_list(*fields):
        if report == 'userpriority':
            metric1 = assigned_names.get(row[0])
            metric2 = priority_display.get(row[1], str(row[1]))

        elif report == 'userqueue':
            metric1 = assigned_names.get(row[0])
            metric2 = queue_titles.get(row[1], str(row[1]))

        elif report == 'userstatus':
            metric1 = assigned_names.get(row[0])
            metric2 = status_display.get(row[1], str(row[1]))

        elif report == 'usermonth':
            metric1 = assigned_names.get(row[0])
            metric2 = u'%s-%s' % (row[1].year, row[1].month)

        elif report == 'useropen':
            metric1 = assigned_names.get(row[0])
            metric2 = _('Open')

        elif report == 'queuepriority':
            metric1 = queue_titles.get(row[0], str(row[0]))
            metric2 = priority_display.get(row[1], str(row[1]))

        elif report == 'queuestatus':
            metric1 = queue_titles.get(row[0], str(row[0]))
            metric2 = status_display.get(row[1], str(row[1]))

        elif report == 'queuemonth':
            metric1 = queue_titles.get(row[0], str(row[0]))
            metric2 = u'%s-%s' % (row[1].year, row[1].month)

        elif report == 'daysuntilticketclosedbymonth':
            metric1 = queue_titles.get(row[0], str(row[0]))
            metric2 = u'%s-%s' % (row[1].year, row[1].month)
            metric3 = (row[2] - row[1]).days

        summarytable[metric1, metric2] += 1
        if metric3:
            if report == 'daysuntilticketclosedbymonth':
                summarytable2[metric1, metric2] += metric3


@helpdesk_staff_member_required
def run_report(request, report):

    report_queryset, query_params, saved_query, redirect = get_report_queryset_or_redirect(
        request, report
    )
    if redirect:
        return redirect
    if request.GET.get('saved_query', None):
        Query(report_queryset, query_to_base64(query_params))

    summarytable = defaultdict(int)
    # a second table for more complex queries
    summarytable2 = defaultdict(int)

    first_ticket = Ticket.objects.all().order_by('created')[0]
    first_month = first_ticket.created.month
    first_year = first_ticket.created.year

    last_ticket = Ticket.objects.all().order_by('-created')[0]
    last_month = last_ticket.created.month
    last_year = last_ticket.created.year

    periods = []
    year, month = first_year, first_month
    working = True
    periods.append("%s-%s" % (year, month))

    while working:
        month += 1
        if month > 12:
            year += 1
            month = 1
        if (year > last_year) or (month > last_month and year >= last_year):
            working = False
        periods.append("%s-%s" % (year, month))

    if report == 'userpriority':
        title = _('User by Priority')
        col1heading = _('User')
        possible_options = [t[1].title() for t in Ticket.PRIORITY_CHOICES]
        charttype = 'bar'

    elif report == 'userqueue':
        title = _('User by Queue')
        col1heading = _('User')
        queue_options = HelpdeskUser(request.user).get_queues()
        possible_options = [q.title for q in queue_options]
        charttype = 'bar'

    elif report == 'userstatus':
        title = _('User by Status')
        col1heading = _('User')
        possible_options = [s[1].title() for s in Ticket.STATUS_CHOICES]
        charttype = 'bar'

    elif report == 'usermonth':
        title = _('User by Month')
        col1heading = _('User')
        possible_options = periods
        charttype = 'date'

    elif report == 'useropen':
        title = _('User by Open Tickets')
        col1heading = _('User')
        possible_options = [_('Open')]
        charttype = 'bar'

    elif report == 'queuepriority':
        title = _('Queue by Priority')
        col1heading = _('Queue')
        possible_options = [t[1].title() for t in Ticket.PRIORITY_CHOICES]
        charttype = 'bar'

    elif report == 'queuestatus':
        title = _('Queue by Status')
        col1heading = _('Queue')
        possible_options = [s[1].title() for s in Ticket.STATUS_CHOICES]
        charttype = 'bar'

    elif report == 'queuemonth':
        title = _('Queue by Month')
        col1heading = _('Queue')
        possible_options = periods
        charttype = 'date'

    elif report == 'daysuntilticketclosedbymonth':
        title = _('Days until ticket closed by Month')
        col1heading = _('Queue')
        possible_options = periods
        charttype = 'date'
    update_summary_tables(report_queryset, report, summarytable, summarytable2)
    if report == 'daysuntilticketclosedbymonth':
        for key in summarytable2.keys():
            summarytable[key] = summarytable2[key] / summarytable[key]

    header1 = sorted(set(list(i for i, _ in summarytable.keys())))

    column_headings = [col1heading] + possible_options

    # Prepare a dict to store totals for each possible option
    table, totals = get_report_table_and_totals(header1, summarytable, possible_options)
    # Pivot the data so that 'header1' fields are always first column
    # in the row, and 'possible_options' are always the 2nd - nth columns.

    # Zip data and headers together in one list for Morris.js charts
    # will get a list like [(Header1, Data1), (Header2, Data2)...]
    seriesnum = 0
    morrisjs_data = []
    for label in column_headings[1:]:
        seriesnum += 1
        datadict = {"x": label}
        for n in range(0, len(table)):
            datadict[n] = table[n][seriesnum]
        morrisjs_data.append(datadict)

    series_names = []
    for series in table:
        series_names.append(series[0])

    # Add total row to table
    total_data = ['Total']
    for hdr in possible_options:
        total_data.append(str(totals[hdr]))

    return render(request, 'helpdesk/report_output.html', {
        'title': title,
        'charttype': charttype,
        'data': table,
        'total_data': total_data,
        'headings': column_headings,
        'series_names': series_names,
        'morrisjs_data': morrisjs_data,
        'from_saved_query': saved_query is not None,
        'saved_query': saved_query,
    })


run_report = staff_member_required(run_report)


@helpdesk_staff_member_required
def save_query(request):
    title = request.POST.get('title', None)
    shared = request.POST.get('shared', False)
    if shared == 'on':  # django only translates '1', 'true', 't' into True
        shared = True
    query_encoded = request.POST.get('query_encoded', None)

    if not title or not query_encoded:
        return HttpResponseRedirect(reverse('helpdesk:list'))

    query = SavedSearch(title=title, shared=shared,
                        query=query_encoded, user=request.user)
    query.save()

    return HttpResponseRedirect('%s?saved_query=%s' % (reverse('helpdesk:list'), query.id))


save_query = staff_member_required(save_query)


@helpdesk_staff_member_required
def delete_saved_query(request, pk):
    query = get_object_or_404(SavedSearch, id=pk, user=request.user)

    if request.method == 'POST':
        query.delete()
        return HttpResponseRedirect(reverse('helpdesk:list'))
    else:
        return render(request, 'helpdesk/confirm_delete_saved_query.html', {'query': query})


delete_saved_query = staff_member_required(delete_saved_query)


class EditUserSettingsView(MustBeStaffMixin, UpdateView):
    template_name = 'helpdesk/user_settings.html'
    form_class = UserSettingsForm
    model = UserSettings
    success_url = reverse_lazy('helpdesk:dashboard')

    def get_object(self, queryset=None):
        return UserSettings.objects.get_or_create(user=self.request.user)[0]


@helpdesk_superuser_required
def email_ignore(request):
    context = {
        'ignore_list': IgnoreEmail.objects.all(),
        'is_manager': is_helpdesk_manager(request.user),
        }
    return render(request, 'helpdesk/email_ignore_list.html', context)

email_ignore = superuser_required(email_ignore)


@helpdesk_superuser_required
def email_ignore_add(request):
    if request.method == 'POST':
        form = EmailIgnoreForm(request.POST)
        if form.is_valid():
            form.save()
            return HttpResponseRedirect(reverse('helpdesk:email_ignore'))
    else:
        # Unbound form: binding empty GET data made the fresh page show
        # 'This field is required.' errors before anything was submitted.
        form = EmailIgnoreForm()

    context = {
        'form': form,
        'is_manager': is_helpdesk_manager(request.user),
    }

    return render(request, 'helpdesk/email_ignore_add.html', context)


email_ignore_add = superuser_required(email_ignore_add)


@helpdesk_superuser_required
def email_ignore_del(request, pk):
    ignore = get_object_or_404(IgnoreEmail, id=pk)
    if request.method == 'POST':
        ignore.delete()
        return HttpResponseRedirect(reverse('helpdesk:email_ignore'))
    else:
        context = {
            'ignore': ignore,
            'is_manager': is_helpdesk_manager(request.user),
        }
        return render(request, 'helpdesk/email_ignore_del.html', context)


email_ignore_del = superuser_required(email_ignore_del)


@helpdesk_staff_member_required
def ticket_cc(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    copies_to = ticket.ticketcc_set.all()
    return render(request, 'helpdesk/ticket_cc_list.html', {
        'copies_to': copies_to,
        'ticket': ticket,
    })


ticket_cc = staff_member_required(ticket_cc)


@helpdesk_staff_member_required
def ticket_cc_add(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    form = None
    if request.method == 'POST':
        form = TicketCCForm(request.POST)
        if form.is_valid():
            user = form.cleaned_data.get('user')
            email = form.cleaned_data.get('email')
            if user and ticket.ticketcc_set.filter(user=user).exists():
                form.add_error(
                    'user', _('Impossible to add twice the same user'))
            elif email and ticket.ticketcc_set.filter(email=email).exists():
                form.add_error('email', _(
                    'Impossible to add twice the same email address'))
            else:
                ticketcc = form.save(commit=False)
                ticketcc.ticket = ticket
                ticketcc.save()
                return HttpResponseRedirect(reverse('helpdesk:ticket_cc', kwargs={'ticket_id': ticket.id}))

    return render(request, 'helpdesk/ticket_cc_add.html', {
        'ticket': ticket,
        'form': form,
        'form_email': TicketCCEmailForm(),
        'form_user': TicketCCUserForm(),
    })


ticket_cc_add = staff_member_required(ticket_cc_add)


@helpdesk_staff_member_required
def ticket_cc_del(request, ticket_id, cc_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    cc = get_object_or_404(TicketCC, ticket__id=ticket_id, id=cc_id)

    if request.method == 'POST':
        cc.delete()
        return HttpResponseRedirect(reverse('helpdesk:ticket_cc', kwargs={'ticket_id': cc.ticket.id}))

    return render(request, 'helpdesk/ticket_cc_del.html', {'ticket': ticket, 'cc': cc})


ticket_cc_del = staff_member_required(ticket_cc_del)


@helpdesk_staff_member_required
def ticket_dependency_add(request, ticket_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)
    if request.method == 'POST':
        form = TicketDependencyForm(ticket, request.POST)
        if form.is_valid():
            ticketdependency = form.save(commit=False)
            ticketdependency.ticket = ticket
            if ticketdependency.ticket != ticketdependency.depends_on:
                ticketdependency.save()
            return redirect(ticket.get_absolute_url())
    else:
        form = TicketDependencyForm(ticket)
    return render(request, 'helpdesk/ticket_dependency_add.html', {
        'ticket': ticket,
        'form': form,
    })


ticket_dependency_add = staff_member_required(ticket_dependency_add)


@helpdesk_staff_member_required
def ticket_dependency_del(request, ticket_id, dependency_id):
    dependency = get_object_or_404(
        TicketDependency, ticket__id=ticket_id, id=dependency_id)
    if request.method == 'POST':
        dependency.delete()
        return HttpResponseRedirect(reverse('helpdesk:view', args=[ticket_id]))
    return render(request, 'helpdesk/ticket_dependency_del.html', {'dependency': dependency})


ticket_dependency_del = staff_member_required(ticket_dependency_del)


@helpdesk_staff_member_required
def ticket_resolves_add(request, ticket_id):
    depends_on = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, depends_on)
    if request.method == 'POST':
        form = TicketResolvesForm(depends_on, request.POST)
        if form.is_valid():
            ticketdependency = form.save(commit=False)
            ticketdependency.depends_on = depends_on
            if ticketdependency.ticket != ticketdependency.depends_on:
                ticketdependency.save()
            return redirect(depends_on.get_absolute_url())
    else:
        form = TicketResolvesForm(depends_on)
    return render(request, 'helpdesk/ticket_resolves_add.html', {
        'depends_on': depends_on,
        'form': form,
    })


ticket_resolves_add = staff_member_required(ticket_resolves_add)

        
@helpdesk_staff_member_required
def ticket_resolves_del(request, ticket_id, dependency_id):
    dependency = get_object_or_404(
        TicketDependency, ticket__id=ticket_id, id=dependency_id)
    depends_on_id = dependency.depends_on.id
    if request.method == 'POST':
        dependency.delete()
        return HttpResponseRedirect(reverse('helpdesk:view', args=[depends_on_id]))
    return render(request, 'helpdesk/ticket_dependency_del.html', {'dependency': dependency})

ticket_resolves_del = staff_member_required(ticket_resolves_del)


@helpdesk_staff_member_required
def attachment_del(request, ticket_id, attachment_id):
    ticket = get_object_or_404(Ticket, id=ticket_id)
    ticket_perm_check(request, ticket)

    attachment = get_object_or_404(FollowUpAttachment, id=attachment_id)
    if request.method == 'POST':
        attachment.delete()
        return HttpResponseRedirect(reverse('helpdesk:view', args=[ticket_id]))
    return render(request, 'helpdesk/ticket_attachment_del.html', {
        'attachment': attachment,
        'filename': attachment.filename,
    })


def _serve_attachment_file(attachment):
    """Build an inline FileResponse for a stored attachment file, or None
    when the file is missing from storage."""
    try:
        file_handle = attachment.file.open('rb')
    except (FileNotFoundError, OSError, ValueError):
        return None
    # FollowUpAttachment carries its own ``filename``/``mime_type`` fields;
    # the simpler SentEmailAttachment only has the storage path.
    filename = getattr(attachment, 'filename', None) or \
        os.path.basename(attachment.file.name)
    content_type = getattr(attachment, 'mime_type', None) or \
        mimetypes.guess_type(filename, strict=False)[0] or \
        'application/octet-stream'
    response = FileResponse(
        file_handle,
        as_attachment=False,
        filename=filename,
        content_type=content_type,
    )
    # User-uploaded content served from our own origin: never let the
    # browser sniff it into an executable type.
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def attachment_view(request, ticket_id, attachment_id):
    """Serve a follow-up attachment to logged-in users who are allowed to
    see the parent ticket.

    This replaces the raw ``/media/`` URLs, which were reachable by anyone
    holding the link - including logged-out visitors. Attachment files are
    no longer exposed as static media; every download goes through this
    view and its access check.
    """
    ticket = get_object_or_404(Ticket, id=ticket_id)
    # Bind the attachment to the ticket in the URL so an attachment can
    # never be fetched under another ticket's (or namespace's) URL.
    attachment = get_object_or_404(
        FollowUpAttachment, id=attachment_id, followup__ticket=ticket)

    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), reverse('helpdesk:login'))

    if not user_can_view_ticket(request.user, ticket):
        raise PermissionDenied(
            "You do not have permission to view this ticket's attachments.")

    response = _serve_attachment_file(attachment)
    if response is None:
        raise Http404
    return response


def sent_email_attachment_view(request, email_id, attachment_id):
    """Serve an attachment of a sent e-mail.

    Large attachments are emailed as download links instead of being
    attached to the message, and the recipients are external people with
    no account here - so the emailed link carries a signed ``?token=``
    minted at send time. ``/media/`` is blocked at the web server, so this
    token is the only way a logged-out recipient can fetch the file. The
    token is HMAC-signed (it cannot be forged) and bound to this exact
    e-mail + attachment pair.

    Without a (valid) token the original rules apply: staff only, with the
    same ownership check as ``view_sent_email``.
    """
    token = request.GET.get('token')
    if token:
        try:
            data = signing.loads(token)
        except signing.BadSignature:
            data = None
        if data == {'e': email_id, 'a': attachment_id}:
            attachment = get_object_or_404(
                SentEmailAttachment, id=attachment_id, email__id=email_id)
            response = _serve_attachment_file(attachment)
            if response is None:
                raise Http404
            return response
        # Bogus or mismatched token: fall through to the normal path,
        # which still requires the usual login + ownership checks.

    return _staff_sent_email_attachment(request, email_id, attachment_id)


@helpdesk_staff_member_required
def _staff_sent_email_attachment(request, email_id, attachment_id):
    """Authenticated path: same ownership rules as ``view_sent_email``
    (superusers see all, other staff only their own)."""
    if request.user.is_superuser:
        sent_email = get_object_or_404(SentEmail, id=email_id)
    else:
        sent_email = get_object_or_404(SentEmail, id=email_id, user=request.user)
    attachment = get_object_or_404(
        SentEmailAttachment, id=attachment_id, email=sent_email)

    response = _serve_attachment_file(attachment)
    if response is None:
        raise Http404
    return response


def calc_average_nbr_days_until_ticket_resolved(Tickets):
    # Fetch only the two date columns instead of full ticket instances
    # (this queryset can span tens of thousands of tickets), preserving
    # the historical per-ticket truncated-day calculation.
    nbr_closed_tickets = 0
    days_per_ticket = 0
    for modified, created in Tickets.values_list('modified', 'created'):
        days_per_ticket += (modified - created).days
        nbr_closed_tickets += 1

    if nbr_closed_tickets > 0:
        return days_per_ticket / nbr_closed_tickets
    return 0


def calc_basic_ticket_stats(Tickets):
    # all not closed tickets (open, reopened, resolved,) - independent of user
    all_open_tickets = Tickets.exclude(status=Ticket.CLOSED_STATUS)
    today = datetime.today()

    # Timezone-aware datetimes: comparing against naive dates raised
    # RuntimeWarnings and shifted the 60-day window depending on the
    # server's local timezone.
    date_30 = make_aware(date_rel_to_today(today, 30))
    date_60 = make_aware(date_rel_to_today(today, 60))

    # > 0 & <= 30
    N_ota_le_30 = all_open_tickets.filter(created__gte=date_30).count()

    # >= 30 & <= 60
    N_ota_le_60_ge_30 = all_open_tickets.filter(
        created__gte=date_60, created__lte=date_30).count()

    # >= 60
    N_ota_ge_60 = all_open_tickets.filter(created__lte=date_60).count()

    # (O)pen (T)icket (S)tats
    ots = list()
    # label, number entries, color, sort_string
    ots.append(['Tickets < 30 days', N_ota_le_30, 'success',
                sort_string(date_30.strftime(CUSTOMFIELD_DATE_FORMAT), ''), ])
    ots.append(['Tickets 30 - 60 days', N_ota_le_60_ge_30,
                'success' if N_ota_le_60_ge_30 == 0 else 'warning',
                sort_string(date_60.strftime(CUSTOMFIELD_DATE_FORMAT),
                            date_30.strftime(CUSTOMFIELD_DATE_FORMAT)), ])
    ots.append(['Tickets > 60 days', N_ota_ge_60,
                'success' if N_ota_ge_60 == 0 else 'danger',
                sort_string('', date_60.strftime(CUSTOMFIELD_DATE_FORMAT)), ])

    # all closed tickets - independent of user.
    all_closed_tickets = Tickets.filter(status=Ticket.CLOSED_STATUS)
    average_nbr_days_until_ticket_closed = \
        calc_average_nbr_days_until_ticket_resolved(all_closed_tickets)
    # all closed tickets that were opened in the last 60 days.
    all_closed_last_60_days = all_closed_tickets.filter(
        created__gte=date_60)
    average_nbr_days_until_ticket_closed_last_60_days = \
        calc_average_nbr_days_until_ticket_resolved(all_closed_last_60_days)

    # put together basic stats
    basic_ticket_stats = {
        'average_nbr_days_until_ticket_closed': average_nbr_days_until_ticket_closed,
        'average_nbr_days_until_ticket_closed_last_60_days':
            average_nbr_days_until_ticket_closed_last_60_days,
        'open_ticket_stats': ots,
    }
    return basic_ticket_stats


def get_color_for_nbr_days(nbr_days):
    if nbr_days < 5:
        color_string = 'green'
    elif nbr_days < 10:
        color_string = 'orange'
    else:  # more than 10 days
        color_string = 'red'

    return color_string


def days_since_created(today, ticket):
    return (today - ticket.created).days


def date_rel_to_today(today, offset):
    return today - timedelta(days=offset)


def sort_string(begin, end):
    return 'sort=created&date_from=%s&date_to=%s&status=%s&status=%s&status=%s' % (
        begin, end, Ticket.OPEN_STATUS, Ticket.REOPENED_STATUS, Ticket.RESOLVED_STATUS)


@helpdesk_staff_member_required
def checklist_templates(request, checklist_template_id=None):
    checklist_template = None
    if checklist_template_id:
        checklist_template = get_object_or_404(ChecklistTemplate, id=checklist_template_id)
    form = ChecklistTemplateForm(request.POST or None, instance=checklist_template)
    if form.is_valid():
        form.save()
        return redirect('helpdesk:checklist_templates')
    return render(request, 'helpdesk/checklist_templates.html', {
        'checklists': ChecklistTemplate.objects.all(),
        'checklist_template': checklist_template,
        'form': form
    })


@helpdesk_staff_member_required
def delete_checklist_template(request, checklist_template_id):
    checklist_template = get_object_or_404(ChecklistTemplate, id=checklist_template_id)
    if request.method == 'POST':
        checklist_template.delete()
        return redirect('helpdesk:checklist_templates')
    return render(request, 'helpdesk/checklist_template_confirm_delete.html', {
        'checklist_template': checklist_template,
    })
