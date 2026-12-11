"""Small UI building blocks used across templates: icons, status/priority glyphs, avatars."""

import hashlib
import re

from django import template
from django.utils import timezone
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

register = template.Library()

# 16px line icons, 1.5 stroke. Drawn for this project; keep the set small.
ICONS = {
    "inbox": '<path d="M2.5 9.5h3l1 2h3l1-2h3"/><path d="M2.5 9.5 4 3.5h8l1.5 6v3h-11z"/>',
    "list": '<path d="M5.5 4h8M5.5 8h8M5.5 12h8"/><circle cx="2.75" cy="4" r=".6" fill="currentColor"/><circle cx="2.75" cy="8" r=".6" fill="currentColor"/><circle cx="2.75" cy="12" r=".6" fill="currentColor"/>',
    "board": '<rect x="2" y="2.5" width="12" height="11" rx="1.5"/><path d="M6 2.5v11M10 2.5v7"/>',
    "folder": '<path d="M2 4.5c0-.6.4-1 1-1h3l1.5 1.5H13c.6 0 1 .4 1 1v6c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z"/>',
    "users": '<circle cx="6" cy="5.5" r="2.25"/><path d="M2 13c.4-2.2 2-3.5 4-3.5s3.6 1.3 4 3.5"/><path d="M10.5 3.4a2.25 2.25 0 0 1 0 4.2M12 9.8c1 .5 1.8 1.6 2 3.2"/>',
    "plus": '<path d="M8 3v10M3 8h10"/>',
    "bell": '<path d="M4 11V7a4 4 0 0 1 8 0v4l1 1.5H3z"/><path d="M6.5 14h3"/>',
    "search": '<circle cx="7" cy="7" r="4.25"/><path d="m10.25 10.25 3.25 3.25"/>',
    "chevron-down": '<path d="m4.5 6.5 3.5 3.5 3.5-3.5"/>',
    "chevron-right": '<path d="m6.5 4.5 3.5 3.5-3.5 3.5"/>',
    "x": '<path d="m4 4 8 8M12 4l-8 8"/>',
    "check": '<path d="m3.5 8.5 3 3 6-7"/>',
    "calendar": '<rect x="2.5" y="3.5" width="11" height="10" rx="1.5"/><path d="M2.5 6.5h11M5.5 2v3M10.5 2v3"/>',
    "paperclip": '<path d="m13 7.5-5 5a3 3 0 0 1-4.25-4.25l5.5-5.5a2 2 0 0 1 2.8 2.8L6.6 11a1 1 0 0 1-1.4-1.4L10 4.8"/>',
    "comment": '<path d="M2.5 4c0-.8.7-1.5 1.5-1.5h8c.8 0 1.5.7 1.5 1.5v6c0 .8-.7 1.5-1.5 1.5H6.5L3.5 14v-2.5H4c-.8 0-1.5-.7-1.5-1.5z"/>',
    "more": '<circle cx="3.5" cy="8" r=".75" fill="currentColor"/><circle cx="8" cy="8" r=".75" fill="currentColor"/><circle cx="12.5" cy="8" r=".75" fill="currentColor"/>',
    "trash": '<path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.5 9h6l.5-9"/>',
    "edit": '<path d="m10.5 2.5 3 3L6 13H3v-3z"/>',
    "sun": '<circle cx="8" cy="8" r="2.75"/><path d="M8 1.5v1.5M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1 1M11.6 11.6l1 1M3.4 12.6l1-1M11.6 4.4l1-1"/>',
    "moon": '<path d="M13 9.5A5.5 5.5 0 0 1 6.5 3a5.5 5.5 0 1 0 6.5 6.5z"/>',
    "monitor": '<rect x="2" y="3" width="12" height="8" rx="1.25"/><path d="M6 14h4M8 11v3"/>',
    "logout": '<path d="M6.5 13.5H3.5a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1h3M10.5 11l3-3-3-3M13.5 8h-7"/>',
    "filter": '<path d="M2.5 3.5h11l-4.25 5v4l-2.5 1.5v-5.5z"/>',
    "settings": '<circle cx="8" cy="8" r="2"/><path d="M8 1.75v1.5M8 12.75v1.5M14.25 8h-1.5M3.25 8h-1.5M12.4 3.6l-1.05 1.05M4.65 11.35 3.6 12.4M12.4 12.4l-1.05-1.05M4.65 4.65 3.6 3.6"/>',
    "tag": '<path d="M2.5 2.5h5l6 6-5 5-6-6z"/><circle cx="5.25" cy="5.25" r=".75" fill="currentColor"/>',
    "clock": '<circle cx="8" cy="8" r="5.75"/><path d="M8 4.75V8l2 1.5"/>',
    "subtask": '<path d="M4 2.5v6.5a2 2 0 0 0 2 2h6"/><path d="m10 9 2 2-2 2"/>',
    "menu": '<path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11"/>',
    "upload": '<path d="M8 10.5V2.5M5 5.5l3-3 3 3M2.5 10.5v2a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-2"/>',
    "external": '<path d="M9 2.5h4.5V7M13.5 2.5 7.5 8.5M11.5 9.5v3a1 1 0 0 1-1 1h-7a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1h3"/>',
    "bolt": '<path d="M9 1.75 3.5 9h4l-.75 5.25L12.5 7h-4z"/>',
    "plug": '<path d="M6 2v3M10 2v3M4 5h8v2.5a4 4 0 0 1-8 0zM8 11.5V14"/>',
    "arrow-down": '<path d="M8 3v10M4.5 9.5 8 13l3.5-3.5"/>',
    "chart": '<path d="M2.5 13.5h11"/><path d="M4.5 13.5v-4M8 13.5v-8M11.5 13.5V8"/>',
    "report": '<path d="M4 1.75h5.5L12.5 4.75v9.5H4z"/><path d="M9.5 1.75v3h3M6.25 8.25h4M6.25 10.75h4"/>',
    "download": '<path d="M8 2.5v8M5 7.5l3 3 3-3M2.5 10.5v2a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-2"/>',
    "chevron-left": '<path d="m9.5 4.5-3.5 3.5 3.5 3.5"/>',
    "user": '<circle cx="8" cy="5.5" r="2.75"/><path d="M2.75 14c.5-2.75 2.6-4.25 5.25-4.25s4.75 1.5 5.25 4.25"/>',
}


@register.simple_tag
def icon(name, size=16, cls=""):
    body = ICONS.get(name, "")
    return mark_safe(
        f'<svg class="shrink-0 {escape(cls)}" width="{int(size)}" height="{int(size)}" viewBox="0 0 16 16" fill="none" '
        f'stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{body}</svg>'
    )


# Status glyphs: a ring that fills as work progresses.
_STATUS_FILL = {"backlog": 0, "todo": 0, "in_progress": 0.5, "in_review": 0.75, "done": 1}
_STATUS_VAR = {
    "backlog": "--s-backlog",
    "todo": "--s-todo",
    "in_progress": "--s-progress",
    "in_review": "--s-review",
    "done": "--s-done",
}


# Full class names, so Tailwind finds them when it scans this file.
_STATUS_BG = {
    "backlog": "bg-s-backlog",
    "todo": "bg-s-todo",
    "in_progress": "bg-s-progress",
    "in_review": "bg-s-review",
    "done": "bg-s-done",
}


@register.filter
def status_bg(status):
    return _STATUS_BG.get(status, "bg-ink-faint")


@register.simple_tag
def status_icon(status, size=14):
    color = f"var({_STATUS_VAR.get(status, '--s-todo')})"
    s = int(size)
    if status == "done":
        inner = (
            f'<circle cx="7" cy="7" r="6" fill="{color}"/>'
            '<path d="m4.25 7.25 1.9 1.9 3.6-4" fill="none" stroke="var(--surface)" stroke-width="1.6" '
            'stroke-linecap="round" stroke-linejoin="round"/>'
        )
    elif status == "backlog":
        inner = f'<circle cx="7" cy="7" r="5.5" fill="none" stroke="{color}" stroke-width="1.5" stroke-dasharray="2 2.3"/>'
    else:
        fill = _STATUS_FILL.get(status, 0)
        inner = f'<circle cx="7" cy="7" r="5.5" fill="none" stroke="{color}" stroke-width="1.5"/>'
        if fill:
            # Pie wedge drawn with a thick dashed circle.
            circ = 2 * 3.14159 * 2.5
            inner += (
                f'<circle cx="7" cy="7" r="2.5" fill="none" stroke="{color}" stroke-width="5" '
                f'stroke-dasharray="{circ * fill:.2f} {circ:.2f}" transform="rotate(-90 7 7)"/>'
            )
    return mark_safe(f'<svg class="shrink-0" width="{s}" height="{s}" viewBox="0 0 14 14" aria-hidden="true">{inner}</svg>')


@register.simple_tag
def priority_icon(priority, size=14):
    s = int(size)
    if priority == "urgent":
        body = (
            '<rect x="1" y="1" width="12" height="12" rx="3" fill="var(--danger)"/>'
            '<path d="M7 3.75v4" stroke="#fff" stroke-width="1.75" stroke-linecap="round"/>'
            '<circle cx="7" cy="10.1" r="1" fill="#fff"/>'
        )
    else:
        level = {"low": 1, "medium": 2, "high": 3}.get(priority, 0)
        bars = []
        for i, h in enumerate((4, 7, 10)):
            x = 2 + i * 4
            color = "currentColor" if i < level else "var(--line-strong)"
            bars.append(f'<rect x="{x}" y="{12 - h}" width="2.5" height="{h}" rx=".6" fill="{color}"/>')
        body = "".join(bars)
    return mark_safe(
        f'<svg class="shrink-0 text-ink-muted" width="{s}" height="{s}" viewBox="0 0 14 14" aria-hidden="true">{body}</svg>'
    )


# Avatar tones: muted inks that read on both themes.
_AVATAR_TONES = ["#3c5a78", "#5a4a7a", "#2f6b5e", "#7a5232", "#6b3f4f", "#4a6a2f", "#3f5f8f", "#705c2a"]


def initials(name):
    parts = [p for p in re.split(r"\s+", (name or "").strip()) if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


@register.simple_tag
def avatar(user, size=24):
    if not user:
        return format_html(
            '<span class="inline-grid place-items-center shrink-0 rounded-full border border-dashed border-line-strong text-ink-faint" '
            'style="width:{0}px;height:{0}px" title="Unassigned">{1}</span>',
            size,
            icon("user", max(10, int(size * 0.55))),
        )
    tone = _AVATAR_TONES[int(hashlib.md5(str(user.pk).encode()).hexdigest(), 16) % len(_AVATAR_TONES)]
    font = max(9, round(size * 0.4))
    return format_html(
        '<span class="inline-grid place-items-center shrink-0 rounded-full font-medium text-white select-none" '
        'style="width:{0}px;height:{0}px;background:{1};font-size:{2}px;letter-spacing:.02em" title="{3}">{4}</span>',
        size,
        tone,
        font,
        user.full_name or user.email,
        initials(user.full_name or user.email),
    )


@register.filter
def due_tone(date):
    """CSS class for a due date: overdue in danger, today highlighted."""
    if not date:
        return "text-ink-faint"
    today = timezone.localdate()
    if date < today:
        return "text-danger"
    if date == today:
        return "text-ink font-medium"
    return "text-ink-muted"


@register.filter
def due_label(date):
    if not date:
        return ""
    today = timezone.localdate()
    delta = (date - today).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Tomorrow"
    if delta == -1:
        return "Yesterday"
    if date.year == today.year:
        return f"{date.day} {date:%b}"
    return f"{date.day} {date:%b %Y}"


@register.simple_tag(takes_context=True)
def query(context, **kwargs):
    """Rebuild the current querystring with some keys replaced (None removes a key)."""
    params = context["request"].GET.copy()
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else "?"


@register.filter
def filesize(num):
    num = int(num or 0)
    for unit in ("B", "KB", "MB"):
        if num < 1024:
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


@register.filter
def control(bound_field, extra=""):
    """Render a form field's widget with the design-system class for its type."""
    widget = bound_field.field.widget
    kind = widget.__class__.__name__
    if kind in ("Select", "SelectMultiple", "NullBooleanSelect"):
        cls = "select"
    elif kind == "Textarea":
        cls = "textarea"
    elif kind in ("CheckboxInput",):
        cls = "checkbox"
    else:
        cls = "input"
    attrs = {"class": f"{cls} {widget.attrs.get('class', '')} {extra}".strip()}
    if bound_field.errors:
        attrs["aria-invalid"] = "true"
        attrs["aria-describedby"] = f"{bound_field.auto_id}-error"
    return bound_field.as_widget(attrs=attrs)


@register.filter(needs_autoescape=True)
def mentions(text, autoescape=True):
    """Escape a comment, link URLs, and highlight @handles that belong to real people."""
    from django.utils.html import urlize

    from apps.accounts.models import User
    from apps.tasks.services import MENTION_RE

    handles = {m.lower() for m in MENTION_RE.findall(text or "")}
    known = set(User.objects.filter(handle__in=handles).values_list("handle", flat=True)) if handles else set()
    html = urlize(text or "", nofollow=True, autoescape=True)

    def repl(match):
        handle = match.group(1)
        if handle.lower() in known:
            return f'<span class="mention">@{escape(handle)}</span>'
        return match.group(0)

    return mark_safe(MENTION_RE.sub(repl, html))
