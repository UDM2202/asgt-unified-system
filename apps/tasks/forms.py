from django import forms
from django.db.models import Q

from apps.accounts.models import Role, User
from apps.accounts.permissions import visible_products

from .models import Label, Project, Task
from .permissions import can_create_task, visible_projects

DATE = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def assignable_users(project=None):
    """Active people who can see the project's product (Admins and Managers see every product)."""
    qs = User.objects.filter(is_active=True)
    if project is not None:
        qs = qs.filter(Q(role__in=[Role.ADMIN, Role.MANAGER]) | Q(products=project.product_id))
    return qs.distinct().order_by("full_name")


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name", "key", "product", "owner", "status", "start_date", "end_date", "description"]
        widgets = {
            "start_date": DATE,
            "end_date": DATE,
            "description": forms.Textarea(attrs={"rows": 3}),
            "key": forms.TextInput(attrs={"class": "uppercase", "maxlength": 6, "autocomplete": "off"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if self.data.get("key"):
            self.data = self.data.copy()
            self.data["key"] = self.data["key"].strip().upper()
        self.fields["product"].queryset = visible_products(user)
        self.fields["owner"].queryset = User.objects.filter(is_active=True)
        self.fields["owner"].empty_label = "No owner"
        if not self.instance._state.adding:  # UUID pks exist before saving, so check state
            self.fields["key"].disabled = True


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = [
            "title",
            "project",
            "parent",
            "status",
            "priority",
            "assignee",
            "due_date",
            "estimate_hours",
            "labels",
            "external_ref",
            "description",
        ]
        widgets = {
            "title": forms.TextInput(attrs={"placeholder": "What needs doing?", "autocomplete": "off"}),
            "due_date": DATE,
            "description": forms.Textarea(attrs={"rows": 5, "placeholder": "Add details, links or acceptance criteria"}),
            "estimate_hours": forms.NumberInput(attrs={"step": "0.5", "min": "0", "placeholder": "0"}),
            "labels": forms.CheckboxSelectMultiple,
            "parent": forms.HiddenInput,
            "external_ref": forms.URLInput(attrs={"placeholder": "https://github.com/…"}),
        }
        labels = {"assignee": "Assignee", "due_date": "Due date", "external_ref": "External link"}

    def __init__(self, *args, user=None, project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        projects = visible_projects(user).exclude(status=Project.Status.ARCHIVED).order_by("product__order", "name")
        self.fields["project"].queryset = projects
        self.fields["project"].empty_label = None
        self.fields["parent"].queryset = Task.objects.filter(parent__isnull=True)
        self.fields["assignee"].queryset = assignable_users(project)
        self.fields["assignee"].empty_label = "Unassigned"
        self.fields["labels"].queryset = Label.objects.all()

    def clean(self):
        cleaned = super().clean()
        project = cleaned.get("project")
        if project and not can_create_task(self.user, project):
            self.add_error("project", "You can't add tasks to this project.")
        assignee = cleaned.get("assignee")
        if project and assignee and not assignable_users(project).filter(pk=assignee.pk).exists():
            self.add_error("assignee", f"{assignee.full_name} doesn't have access to {project.product.name}.")
        parent = cleaned.get("parent")
        if parent and project and parent.project_id != project.pk:
            self.add_error("project", "A subtask must be in the same project as its parent.")
        return cleaned


class TaskFilterForm(forms.Form):
    """Filters for task lists. Every field is optional; blank means 'any'."""

    DUE_CHOICES = [
        ("", "Any due date"),
        ("overdue", "Overdue"),
        ("today", "Due today"),
        ("week", "Due in 7 days"),
        ("none", "No due date"),
    ]
    SORT_CHOICES = [
        ("-updated_at", "Recently updated"),
        ("due_date", "Due date"),
        ("priority", "Priority"),
        ("-created_at", "Newest"),
    ]

    q = forms.CharField(required=False, widget=forms.TextInput(attrs={"placeholder": "Search tasks", "type": "search"}))
    product = forms.ChoiceField(required=False)
    project = forms.ChoiceField(required=False)
    assignee = forms.ChoiceField(required=False)
    status = forms.ChoiceField(required=False, choices=[("", "Any status"), ("open", "Not done")] + Task.Status.choices)
    priority = forms.ChoiceField(required=False, choices=[("", "Any priority")] + Task.Priority.choices)
    due = forms.ChoiceField(required=False, choices=DUE_CHOICES)
    label = forms.ChoiceField(required=False)
    sort = forms.ChoiceField(required=False, choices=SORT_CHOICES)

    def __init__(self, *args, user=None, fixed_project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].choices = [("", "All products")] + [
            (p.slug, p.name) for p in visible_products(user)
        ]
        self.fields["project"].choices = [("", "All projects")] + [
            (p.key, f"{p.key} {p.name}") for p in visible_projects(user).exclude(status=Project.Status.ARCHIVED)
        ]
        self.fields["assignee"].choices = [("", "Anyone"), ("me", "Me"), ("none", "Unassigned")] + [
            (u.handle, u.full_name) for u in assignable_users(fixed_project)
        ]
        self.fields["label"].choices = [("", "Any label")] + [(l.name, l.name) for l in Label.objects.all()]
        if fixed_project:
            del self.fields["product"]
            del self.fields["project"]

    @property
    def active_count(self):
        if not self.is_bound or not self.is_valid():
            return 0
        return sum(1 for k, v in self.cleaned_data.items() if v and k not in ("q", "sort"))


class LabelForm(forms.ModelForm):
    class Meta:
        model = Label
        fields = ["name", "color"]
        widgets = {"color": forms.TextInput(attrs={"type": "color", "class": "!w-10 !p-0.5"})}
