from django import forms

from .models import Album


class AlbumTitleForm(forms.ModelForm):
    class Meta:
        model = Album
        fields = ("title",)
        labels = {"title": "Album title"}
        widgets = {"title": forms.TextInput(attrs={"placeholder": "Saturday evening walk"})}
