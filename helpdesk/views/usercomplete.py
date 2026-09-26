# myapp/views/complete.py
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import User
from django.contrib import messages
from django.db.models.functions import Lower
from django.db.models import Q

from helpdesk.models import UserProfile
from django.core.paginator import Paginator


def admin_required(view_func):
    decorated_view_func = user_passes_test(lambda u: u.is_superuser, login_url='/login/')(view_func)
    return decorated_view_func

@admin_required
def add_user_complete(request):
    search_query = request.GET.get('q', '').strip()
    show_inactive = request.GET.get('inactive') == '1'

    user_queryset = User.objects.select_related('profile')

    # Determine active or inactive base queryset
    if show_inactive:
        user_queryset = user_queryset.filter(is_active=False)
    else:
        user_queryset = user_queryset.filter(is_active=True)

    # Apply search if present
    if search_query:
        user_queryset = user_queryset.filter(
            Q(username__icontains=search_query) |
            Q(email__icontains=search_query)
        )

    # Order and paginate
    users = user_queryset.order_by(Lower('username'))
    paginator = Paginator(users, 25)
    page_number = request.GET.get('page')
    users_page = paginator.get_page(page_number)

    return render(request, 'helpdesk/usercomplete.html', {
        'users': users_page,
        'search_query': search_query,
        'show_inactive': show_inactive,
    })

@admin_required
def delete_user(request, user_id):
    user = get_object_or_404(User, id=user_id)
    user.delete()
    messages.success(request, 'User deleted successfully.')
    return redirect('helpdesk:usercomplete')

@admin_required
def add_user_phone_number(request):
    if request.method == 'POST':
        user_id = request.POST.get('user')
        phone_number = request.POST.get('phone_number')
        designation = request.POST.get('designation')
        name_prefix = request.POST.get('name_prefix')

        user = get_object_or_404(User, id=user_id)
        profile, created = UserProfile.objects.get_or_create(user=user)
        profile.phone_number = phone_number
        profile.designation = designation
        profile.name_prefix = name_prefix
        profile.save()

        messages.success(request, f"Profile updated for {user.username}.")
        return redirect('helpdesk:usercomplete')

    users = User.objects.all().order_by('username')
    return render(request, 'helpdesk/add_user_phone.html', {'users': users})


