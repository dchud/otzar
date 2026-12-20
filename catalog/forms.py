from django import forms

from catalog.relators import SEPARATOR, parse_roles, role_names


class RolesField(forms.CharField):
    """A person's roles, typed and shown in English: "editor; translator".

    The value is the list of relator codes a Contribution stores.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault("required", False)
        kwargs.setdefault(
            "help_text",
            f"In English, with a semicolon between: editor{SEPARATOR} "
            "translator.",
        )
        super().__init__(**kwargs)

    def to_python(self, value):
        return parse_roles(super().to_python(value))

    def prepare_value(self, value):
        if isinstance(value, list):
            return role_names(value, f"{SEPARATOR} ")
        return value

    def has_changed(self, initial, data):
        return self.to_python(data) != (initial or [])
