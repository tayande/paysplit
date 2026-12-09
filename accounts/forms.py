from django.contrib.auth.forms import UserChangeForm, UserCreationForm

from .models import User


class PaySplitUserCreationForm(UserCreationForm):
    class Meta:
        model = User
        fields = ("email", "first_name", "last_name")


class PaySplitUserChangeForm(UserChangeForm):
    class Meta:
        model = User
        fields = "__all__"