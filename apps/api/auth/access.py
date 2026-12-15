"""Who may call an endpoint: the FastAPI dependencies every router uses.

Two questions are answered here, in this order:

1. **Is there a session?** `require_user` reads `Authorization: Bearer
   <token>` and answers 401 when the token is missing, unknown or expired.
2. **Does this person belong to the workspace that holds the resource?**
   One `require_*` dependency per kind of id in a path. Each looks the id up,
   follows it to its project and the project to its workspace, and checks
   `workspace_member`, all in one query. A missing id and someone else's id
   both answer the same 404, so nobody learns what exists.

Every endpoint with an id in its path declares the matching dependency, e.g.

    @router.get("/sheet-revisions/{revision_id}/snap",
                dependencies=[Depends(require_revision)])

and `tests/test_auth_access.py` walks the route table and fails when one
does not (`RESOLVERS` maps each path parameter to its dependency). Ids that
arrive in a body or a query (`POST /alignments`, the chat stream) are
checked inside the endpoint with `authorize()`.

The checks use their own short database session, so an endpoint that waits
on a model for minutes (the chat stream) does not hold a connection for it.

With `AUTH_REQUIRED=0` both checks are skipped: no session is needed and
the endpoint itself answers 404 for an unknown id, as before accounts.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlmodel import Session, col, select

from auth.sessions import user_for_token
from config import get_settings
from db import get_engine
from index.models import (
    CompanyDocument,
    CompanyEntity,
    CompanyRelation,
    Document,
    Element,
    Finding,
    Lesson,
    Measurement,
    Notice,
    Project,
    ReviewComment,
    ReviewPattern,
    Rule,
    RuleList,
    Run,
    Sheet,
    SheetRevision,
    User,
    WorkspaceMember,
)

bearer = HTTPBearer(
    auto_error=False,
    scheme_name="session",
    description="The session token from POST /auth/signup, /auth/login or /auth/guest.",
)

NOT_LOGGED_IN = "Log in to continue."


@dataclass(frozen=True)
class SessionUser:
    """The person making a request, as read from their session.

    Attributes:
        id: The account's id.
        email: Lower-case email; None for a guest.
        name: The name shown in the interface, e.g. "Sam Drafter".
        is_guest: True for a guest trying the demo.
    """

    id: str
    email: str | None
    name: str
    is_guest: bool

    @classmethod
    def of(cls, user: User) -> SessionUser:
        """Return the request's view of an account row."""
        return cls(id=user.id, email=user.email, name=user.name, is_guest=user.is_guest)


def _not_logged_in() -> HTTPException:
    return HTTPException(401, detail=NOT_LOGGED_IN, headers={"WWW-Authenticate": "Bearer"})


def optional_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> SessionUser | None:
    """Return the person whose session token came with the request, if any.

    Args:
        credentials: The `Authorization: Bearer` header, read by FastAPI.

    Returns:
        The person, or None when there is no header or the token is unknown
        or expired.
    """
    if credentials is None or not credentials.credentials:
        return None
    with Session(get_engine()) as session:
        user = user_for_token(session, credentials.credentials)
        return SessionUser.of(user) if user else None


OptionalUser = Annotated[SessionUser | None, Depends(optional_user)]


def session_user(user: OptionalUser) -> SessionUser:
    """Return the signed-in person; a session is needed even with `AUTH_REQUIRED=0`.

    Raises:
        HTTPException: 401 when there is no valid session.
    """
    if user is None:
        raise _not_logged_in()
    return user


def require_user(user: OptionalUser) -> SessionUser | None:
    """Return the signed-in person, refusing the request when there is none.

    Returns:
        The person; None only with `AUTH_REQUIRED=0` and no session.

    Raises:
        HTTPException: 401 when accounts are on and there is no valid session.
    """
    if user is None and get_settings().auth_required:
        raise _not_logged_in()
    return user


UserDep = Annotated[SessionUser | None, Depends(require_user)]


# ---------------------------------------------------------------------------
# Membership
# ---------------------------------------------------------------------------

# Each kind of id in a path: the table it names, and the 404 message (the
# same whether the row is missing or belongs to another workspace).
_CHILDREN: dict[str, tuple[Any, str]] = {
    "revision_id": (SheetRevision, "Sheet not found."),
    "document_id": (Document, "Document not found."),
    "element_id": (Element, "Element not found."),
    "sheet_id": (Sheet, "Sheet not found."),
    "finding_id": (Finding, "Finding not found."),
    "notice_id": (Notice, "Notice not found."),
    "run_id": (Run, "Run not found."),
    "measurement_id": (Measurement, "Measurement not found."),
}
# Rows that belong to a project or, with no project, straight to a workspace
# (company documents, company rule lists and their rules, the company graph,
# past review comments and patterns).
_SCOPED: dict[str, tuple[Any, str]] = {
    "rule_id": (Rule, "Rule not found."),
    "rule_list_id": (RuleList, "Rule list not found."),
    "company_document_id": (CompanyDocument, "Company document not found."),
    "entity_id": (CompanyEntity, "Entity not found."),
    "relation_id": (CompanyRelation, "Relation not found."),
    "review_pattern_id": (ReviewPattern, "Pattern not found."),
    "review_comment_id": (ReviewComment, "Comment not found."),
}
_WORKSPACE_MISSING = "Workspace not found. Check the link."
_PROJECT_MISSING = "Project not found. Check the link."
_LESSON_MISSING = "Lesson not found."


def _membership(user_id: str) -> Any:
    # "The workspace is one of this person's", as a query to join onto.
    return select(col(WorkspaceMember.role)).where(col(WorkspaceMember.user_id) == user_id)


def _member_of_workspace(session: Session, user_id: str, workspace_id: str | None) -> bool:
    if not workspace_id:
        return False
    query = _membership(user_id).where(col(WorkspaceMember.workspace_id) == workspace_id)
    return session.exec(query).first() is not None


def _member_of_project(session: Session, user_id: str, project_id: str) -> bool:
    query = (
        _membership(user_id)
        .join(Project, col(Project.workspace_id) == col(WorkspaceMember.workspace_id))
        .where(col(Project.id) == project_id)
    )
    return session.exec(query).first() is not None


def _member_of_child(session: Session, user_id: str, model: Any, row_id: str) -> bool:
    # Row -> its project -> the project's workspace -> this person's membership.
    query = (
        _membership(user_id)
        .join(Project, col(Project.workspace_id) == col(WorkspaceMember.workspace_id))
        .join(model, col(model.project_id) == col(Project.id))
        .where(col(model.id) == row_id)
    )
    return session.exec(query).first() is not None


def _member_of_scoped(session: Session, user_id: str, model: Any, row_id: str) -> bool:
    # A row with a project goes through the project (the project's workspace
    # decides); a row with no project belongs to its workspace directly.
    project_column = getattr(model, "project_id", None)
    if project_column is None:
        workspace_id = session.exec(
            select(col(model.workspace_id)).where(col(model.id) == row_id)
        ).first()
        return _member_of_workspace(session, user_id, workspace_id)
    row = session.exec(
        select(col(model.workspace_id), col(project_column)).where(col(model.id) == row_id)
    ).first()
    if row is None:
        return False
    workspace_id, project_id = row
    if project_id:
        return _member_of_project(session, user_id, project_id)
    return _member_of_workspace(session, user_id, workspace_id)


def _member_of_lesson(session: Session, user_id: str, lesson_id: str) -> bool:
    # A lesson belongs to a workspace, or (older rows) only to the project it came from.
    row = session.exec(
        select(col(Lesson.workspace_id), col(Lesson.project_id)).where(col(Lesson.id) == lesson_id)
    ).first()
    if row is None:
        return False
    workspace_id, project_id = row
    if workspace_id:
        return _member_of_workspace(session, user_id, workspace_id)
    return bool(project_id) and _member_of_project(session, user_id, project_id)


def authorize(user: SessionUser | None, param: str, value: str) -> None:
    """Refuse the request unless the person belongs to the workspace holding a resource.

    Use it for ids that arrive in a body or a query; ids in a path use the
    `require_*` dependencies, which call this.

    Args:
        user: The person, from `require_user`.
        param: Which kind of id, named like the path parameter, e.g.
            "project_id", "workspace_id", "revision_id" or "lesson_id".
        value: The id.

    Raises:
        HTTPException: 401 when accounts are on and there is no session;
            404 when the resource does not exist or is in a workspace the
            person does not belong to.
        KeyError: If `param` is not a kind of id this module knows.
    """
    if not get_settings().auth_required:
        return
    if user is None:
        raise _not_logged_in()
    with Session(get_engine()) as session:
        if param == "workspace_id":
            allowed, message = _member_of_workspace(session, user.id, value), _WORKSPACE_MISSING
        elif param == "project_id":
            allowed, message = _member_of_project(session, user.id, value), _PROJECT_MISSING
        elif param == "lesson_id":
            allowed, message = _member_of_lesson(session, user.id, value), _LESSON_MISSING
        elif param in _SCOPED:
            model, message = _SCOPED[param]
            allowed = _member_of_scoped(session, user.id, model, value)
        else:
            model, message = _CHILDREN[param]
            allowed = _member_of_child(session, user.id, model, value)
    if not allowed:
        raise HTTPException(404, detail=message)


def workspaces_of(session: Session, user_id: str) -> list[tuple[str, str]]:
    """Return the workspaces a person belongs to, the one they joined first first.

    Args:
        session: Open database session.
        user_id: The account.

    Returns:
        [(workspace id, role), ...] where role is "owner" or "member".
        Empty if they belong to none.
    """
    rows = session.exec(
        select(col(WorkspaceMember.workspace_id), col(WorkspaceMember.role))
        .where(col(WorkspaceMember.user_id) == user_id)
        .order_by(col(WorkspaceMember.created_at), col(WorkspaceMember.workspace_id))
    ).all()
    return [(workspace_id, role) for workspace_id, role in rows]


# ---------------------------------------------------------------------------
# One dependency per kind of id in a path
# ---------------------------------------------------------------------------


def require_workspace(workspace_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the workspace in the path."""
    authorize(user, "workspace_id", workspace_id)


def require_project(project_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the project's workspace."""
    authorize(user, "project_id", project_id)


def require_revision(revision_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the sheet revision's workspace."""
    authorize(user, "revision_id", revision_id)


def require_document(document_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the document's workspace."""
    authorize(user, "document_id", document_id)


def require_element(element_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the element's workspace."""
    authorize(user, "element_id", element_id)


def require_sheet(sheet_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the sheet's workspace."""
    authorize(user, "sheet_id", sheet_id)


def require_finding(finding_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the finding's workspace."""
    authorize(user, "finding_id", finding_id)


def require_rule(rule_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the rule's workspace."""
    authorize(user, "rule_id", rule_id)


def require_rule_list(rule_list_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the rule list's workspace."""
    authorize(user, "rule_list_id", rule_list_id)


def require_notice(notice_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the notice's workspace."""
    authorize(user, "notice_id", notice_id)


def require_run(run_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the run's workspace."""
    authorize(user, "run_id", run_id)


def require_measurement(measurement_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the measurement's workspace."""
    authorize(user, "measurement_id", measurement_id)


def require_lesson(lesson_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the lesson's workspace."""
    authorize(user, "lesson_id", lesson_id)


def require_company_document(company_document_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the company document's workspace."""
    authorize(user, "company_document_id", company_document_id)


def require_company_entity(entity_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the company entity's workspace."""
    authorize(user, "entity_id", entity_id)


def require_company_relation(relation_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the company relation's workspace."""
    authorize(user, "relation_id", relation_id)


def require_review_pattern(review_pattern_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the review pattern's workspace."""
    authorize(user, "review_pattern_id", review_pattern_id)


def require_review_comment(review_comment_id: str, user: UserDep) -> None:
    """Allow the request only for a member of the review comment's workspace."""
    authorize(user, "review_comment_id", review_comment_id)


def project_in_query(user: OptionalUser, project_id: Annotated[str | None, Query()] = None) -> None:
    """Check `?project_id=` when it is given; without it the request needs nothing.

    For endpoints that are public on their own but show a project's numbers
    when asked (`GET /agents?project_id=`).

    Raises:
        HTTPException: 401 when a project is named and there is no session;
            404 when it is not in one of the person's workspaces.
    """
    if project_id:
        authorize(user, "project_id", project_id)


# Path parameter -> the dependency that checks it. The route-table test
# requires every path parameter of every protected endpoint to be listed
# here (or in `NOT_RESOURCES`) and its dependency to be declared.
RESOLVERS: dict[str, Callable[..., None]] = {
    "workspace_id": require_workspace,
    "project_id": require_project,
    "revision_id": require_revision,
    "document_id": require_document,
    "element_id": require_element,
    "sheet_id": require_sheet,
    "finding_id": require_finding,
    "rule_id": require_rule,
    "rule_list_id": require_rule_list,
    "notice_id": require_notice,
    "run_id": require_run,
    "measurement_id": require_measurement,
    "lesson_id": require_lesson,
    "company_document_id": require_company_document,
    "entity_id": require_company_entity,
    "relation_id": require_company_relation,
    "review_pattern_id": require_review_pattern,
    "review_comment_id": require_review_comment,
}

# Path parameters that name no stored resource (an agent's id names its
# Python definition), so a session is all they need.
NOT_RESOURCES = frozenset({"agent_id"})

# Endpoints anyone may call without a session: (method, path). Files are
# protected by their signed link instead (`auth/signing.py`).
PUBLIC_ENDPOINTS = frozenset(
    {
        ("GET", "/health"),
        ("GET", "/meta/tools"),
        ("GET", "/agents"),
        ("GET", "/files/{key:path}"),
        ("POST", "/auth/signup"),
        ("POST", "/auth/login"),
        ("POST", "/auth/logout"),
        ("GET", "/auth/me"),
        ("POST", "/auth/guest"),
    }
)
