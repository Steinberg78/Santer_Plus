from django import forms
from django.contrib.auth.forms import PasswordChangeForm

from apps.billing.models import Prestation
from apps.core.models import Site, TypeExamen

from .models import User


class LoginForm(forms.Form):
    username = forms.CharField(label="Identifiant professionnel", max_length=150)
    password = forms.CharField(label="Mot de passe", widget=forms.PasswordInput(render_value=False))
    site = forms.ModelChoiceField(
        label="Site de rattachement", queryset=Site.objects.none(), empty_label=None
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["site"].queryset = Site.objects.filter(actif=True)
        self.fields["username"].widget.attrs.update({"autocomplete": "username", "autofocus": True})
        self.fields["password"].widget.attrs.update({"autocomplete": "current-password"})


class TotpForm(forms.Form):
    code = forms.CharField(
        label="Code à 6 chiffres", max_length=7,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "autofocus": True}),
    )


class SecurePasswordChangeForm(PasswordChangeForm):
    def clean_new_password1(self):
        new = self.cleaned_data.get("new_password1")
        if new and self.user.check_password(new):
            raise forms.ValidationError("Le nouveau mot de passe doit être différent de l'actuel.")
        return new


class UserCreateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "telephone", "role", "site", "fonction"]
        labels = {"username": "Identifiant professionnel", "first_name": "Prénom", "last_name": "Nom", "email": "E-mail"}
        help_texts = {"username": "Compte nominatif : prenom.nom ou matricule. Aucun compte partagé."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name", "role", "site"):
            self.fields[name].required = True
        self.fields["site"].queryset = Site.objects.filter(actif=True)

    def clean_username(self):
        username = self.cleaned_data["username"].strip().lower()
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Cet identifiant est déjà attribué.")
        return username


class UserUpdateForm(UserCreateForm):
    class Meta(UserCreateForm.Meta):
        fields = ["first_name", "last_name", "email", "telephone", "role", "site", "fonction"]

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        if editor is not None and editor.pk == self.instance.pk:
            self.fields["role"].disabled = True
            self.fields["role"].help_text = "Vous ne pouvez pas modifier votre propre rôle."


class SiteForm(forms.ModelForm):
    class Meta:
        model = Site
        fields = ["code", "nom", "ville", "adresse", "telephone", "capacite_lits", "actif"]


class TypeExamenForm(forms.ModelForm):
    class Meta:
        model = TypeExamen
        fields = ["code", "libelle", "categorie", "actif"]


class PrestationForm(forms.ModelForm):
    class Meta:
        model = Prestation
        fields = ["code", "libelle", "categorie", "tarif", "actif"]

