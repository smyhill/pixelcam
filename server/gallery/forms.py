import re

from django import forms

from .models import Album


class AlbumTitleForm(forms.ModelForm):
    class Meta:
        model = Album
        fields = ("title",)
        labels = {"title": "Album title"}
        widgets = {"title": forms.TextInput(attrs={"placeholder": "Saturday evening walk"})}


class AlbumWalkNoteForm(forms.ModelForm):
    class Meta:
        model = Album
        fields = ("walk_note",)
        widgets = {"walk_note": forms.Textarea(attrs={"rows": 4, "aria-describedby": "walk-note-help"})}


class DeliveryPreferencesForm(forms.Form):
    email_enabled = forms.BooleanField(label="Email", required=False)
    email = forms.EmailField(label="Email address", required=False, max_length=254,
                             widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    sms_enabled = forms.BooleanField(label="Text messages", required=False)
    phone = forms.CharField(label="Mobile phone", required=False, max_length=32,
                            widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}))

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("email_enabled"):
            cleaned["email"] = ""
        elif "email" in cleaned and not cleaned["email"]:
            self.add_error("email", "Enter an email address for Pixel Post.")

        if not cleaned.get("sms_enabled"):
            cleaned["phone"] = ""
        elif "phone" in cleaned:
            phone = re.sub(r"[\s().-]", "", cleaned["phone"])
            if not re.fullmatch(r"\+[1-9][0-9]{7,14}", phone):
                self.add_error("phone", "Enter a mobile number with its country code, such as +1 202 555 0123.")
            else:
                cleaned["phone"] = phone
        return cleaned

    def destinations(self):
        return {"email": self.cleaned_data["email"], "phone": self.cleaned_data["phone"]}
