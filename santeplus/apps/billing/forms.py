from django import forms

from apps.clinical.models import Patient

from .models import Paiement, Prestation


class InvoicePatientForm(forms.Form):
    identifiant = forms.CharField(label="Identifiant patient", max_length=12,
                                  widget=forms.TextInput(attrs={"placeholder": "SP-000124"}))

    def clean_identifiant(self):
        value = self.cleaned_data["identifiant"].strip().upper()
        patient = Patient.objects.filter(identifiant=value, actif=True).first()
        if patient is None:
            raise forms.ValidationError("Aucun dossier actif ne correspond à cet identifiant.")
        self.patient = patient
        return value


class LineForm(forms.Form):
    prestation = forms.ModelChoiceField(label="Prestation", queryset=Prestation.objects.none(), required=False)
    quantite = forms.IntegerField(label="Quantité", min_value=1, max_value=99, initial=1, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["prestation"].queryset = Prestation.objects.filter(actif=True)

    def clean(self):
        data = super().clean()
        if data.get("prestation") and not data.get("quantite"):
            self.add_error("quantite", "Quantité requise.")
        return data


class BaseLineFormSet(forms.BaseFormSet):
    def clean(self):
        if any(self.errors):
            return
        if not any(f.cleaned_data.get("prestation") for f in self.forms):
            raise forms.ValidationError("Ajoutez au moins une prestation.")


LineFormSet = forms.formset_factory(LineForm, formset=BaseLineFormSet, extra=5, max_num=20)


class PaymentForm(forms.ModelForm):
    class Meta:
        model = Paiement
        fields = ["montant", "mode", "reference"]

    def __init__(self, *args, facture=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.facture = facture
        if facture is not None:
            self.fields["montant"].initial = facture.reste_a_payer
            self.fields["montant"].widget.attrs["max"] = facture.reste_a_payer

    def clean_montant(self):
        montant = self.cleaned_data["montant"]
        if self.facture is not None and montant > self.facture.reste_a_payer:
            raise forms.ValidationError(f"Le montant dépasse le reste à payer ({self.facture.reste_a_payer} FCFA).")
        return montant

    def clean(self):
        data = super().clean()
        if data.get("mode") in (Paiement.Mode.MOBILE, Paiement.Mode.CARTE, Paiement.Mode.VIREMENT) and not data.get("reference"):
            self.add_error("reference", "Référence de transaction obligatoire pour ce mode de paiement.")
        return data


class CancelForm(forms.Form):
    motif = forms.CharField(label="Motif d'annulation", max_length=200)
