"""The board of a project: the items the user keeps in Banco, and what people say about them.

The lines of `tasks.md` are read and written in `backlog.py`.
"""

from django.contrib.auth.models import AbstractBaseUser
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import WorkComment, WorkItem
from workbench.services.runtime import hub

# The board is read again on the same event as the conversations: its columns depend on both.
CHANGED = {"type": "tasks"}


def comment(item: WorkItem, author: AbstractBaseUser, body: str) -> WorkComment:
    made = item.comments.create(author=author, body=body)
    hub.publish(CHANGED)
    return made


def delete_comment(comment: WorkComment, user: AbstractBaseUser) -> None:
    if comment.author_id != user.pk:
        raise WorkbenchError(_("Only who wrote a comment can delete it."))
    comment.delete()
    hub.publish(CHANGED)
