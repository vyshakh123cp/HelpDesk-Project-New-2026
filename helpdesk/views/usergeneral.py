from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import user_passes_test
from django.contrib.auth.models import User
from .forms import CustomUserCreationForm

# Decorator to restrict access to superusers (admins) only
def admin_required(view_func):
    decorated_view_func = user_passes_test(lambda u: u.is_superuser, login_url='/login/')(view_func)
    return decorated_view_func

@admin_required
def add_user_general(request, user_id=None):
    if user_id:
        # Editing an existing user
        user = get_object_or_404(User, id=user_id)
        if request.method == 'POST':
            form = CustomUserCreationForm(request.POST, instance=user)
            if form.is_valid():
                user = form.save()  # Save the user first
                # Handle the groups assignment
                user.groups.set(form.cleaned_data.get('groups', []))  # Assign selected groups
                return redirect('helpdesk:usercomplete')  # Redirect after editing
        else:
            form = CustomUserCreationForm(instance=user)
    else:
        # Adding a new user
        if request.method == 'POST':
            form = CustomUserCreationForm(request.POST)
            if form.is_valid():
                user = form.save()  # Save the user first
                # Handle the groups assignment
                user.groups.set(form.cleaned_data.get('groups', []))  # Assign selected groups
                return redirect('helpdesk:usercomplete')  # Redirect after adding
        else:
            form = CustomUserCreationForm()

    users = User.objects.all()
    return render(request, 'helpdesk/usergeneral.html', {'users': users, 'form': form})
