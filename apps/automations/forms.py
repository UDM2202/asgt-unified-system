import json

from django import forms

from .actions import validate_actions
from .engine import NO_VALUE_OPS, OPERATORS, field_paths
from .models import AutomationRule


class RuleForm(forms.ModelForm):
    conditions_json = forms.CharField(widget=forms.HiddenInput, required=False)
    actions_json = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = AutomationRule
        fields = ["name", "trigger_type", "description", "is_active"]
        labels = {"trigger_type": "When", "is_active": "Turned on"}
        widgets = {"description": forms.Textarea(attrs={"rows": 2, "placeholder": "What this rule is for"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["conditions_json"].initial = json.dumps(self.instance.conditions or [])
        self.fields["actions_json"].initial = json.dumps(self.instance.actions or [])

    def _load(self, name):
        try:
            value = json.loads(self.cleaned_data.get(name) or "[]")
        except ValueError:
            raise forms.ValidationError("The rule couldn't be read. Reload the page and try again.")
        if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
            raise forms.ValidationError("The rule couldn't be read. Reload the page and try again.")
        return value

    def clean(self):
        cleaned = super().clean()
        trigger = cleaned.get("trigger_type")
        conditions = self._load("conditions_json")
        actions = self._load("actions_json")
        errors = []
        paths = field_paths(trigger)
        clean_conditions = []
        for c in conditions:
            field, op, value = c.get("field"), c.get("op"), str(c.get("value", "")).strip()
            if field not in paths:
                errors.append("A condition uses a field this trigger doesn't have. Pick the field again.")
            elif op not in OPERATORS:
                errors.append("A condition is missing its comparison.")
            elif op not in NO_VALUE_OPS and not value:
                errors.append("A condition is missing the value to compare with.")
            clean_conditions.append({"field": field, "op": op, "value": "" if op in NO_VALUE_OPS else value})
        clean_actions = [
            {"type": a.get("type"), "params": {k: str(v).strip() for k, v in (a.get("params") or {}).items() if str(v).strip()}}
            for a in actions
        ]
        errors += validate_actions(clean_actions, trigger)
        for e in errors:
            self.add_error(None, e)
        cleaned["conditions"] = clean_conditions
        cleaned["actions"] = clean_actions
        return cleaned

    def save(self, commit=True):
        rule = super().save(commit=False)
        rule.conditions = self.cleaned_data["conditions"]
        rule.actions = self.cleaned_data["actions"]
        if commit:
            rule.save()
        return rule
