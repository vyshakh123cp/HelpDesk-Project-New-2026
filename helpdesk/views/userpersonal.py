from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import User
from django.contrib import messages
from .forms import UserPersonalDetailsForm, UserProfileForm, CustomSetPasswordForm
from helpdesk.models import UserProfile

def admin_required(view_func):
    decorated_view_func = user_passes_test(lambda u: u.is_superuser, login_url='/login/')(view_func)
    return decorated_view_func

@admin_required
def add_user_personal(request, user_id):
    selected_user = get_object_or_404(User, id=user_id)

    # Create a UserProfile if it doesn't exist
    if not hasattr(selected_user, 'profile'):
        UserProfile.objects.create(user=selected_user)

    # Forms
    form = UserPersonalDetailsForm(instance=selected_user)
    profile_form = UserProfileForm(instance=selected_user.profile)
    password_form = CustomSetPasswordForm(selected_user)

    if request.method == 'POST':
        # Update User Details
        if 'update_details' in request.POST:
            form = UserPersonalDetailsForm(request.POST, instance=selected_user)
            if form.is_valid():
                form.save()
                messages.success(request, 'User details have been updated successfully.')
                return redirect('helpdesk:usercomplete')
            else:
                messages.error(request, 'Please correct the errors below.')

        # Update User Profile
        elif 'update_profile' in request.POST:
            profile_form = UserProfileForm(request.POST, instance=selected_user.profile)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, 'User profile has been updated successfully.')
                return redirect('helpdesk:usercomplete')
            else:
                messages.error(request, 'Please correct the errors below.')

        # Reset Password
        elif 'reset_password' in request.POST:
            password_form = CustomSetPasswordForm(selected_user, request.POST)
            if password_form.is_valid():
                password_form.save()
                messages.success(request, 'Password has been reset successfully.')
                return redirect('helpdesk:usercomplete')
            else:
                messages.error(request, 'Please correct the errors below.')

    return render(request, 'helpdesk/userpersonal.html', {
        'form': form,
        'profile_form': profile_form,
        'password_form': password_form,
        'selected_user': selected_user
    })
