import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from trip_planner.app.routes.errors import public_http_error
from trip_planner.app.schemas.proposal import (
    WorkspaceProposalEvaluationRequest,
    WorkspaceProposalFollowUpRequest,
    WorkspaceProposalHandoffRequest,
    WorkspaceProposalHandoffResponse,
    WorkspaceProposalReceiptHandoffResponse,
    WorkspaceProposalReoptimizeRequest,
    WorkspaceProposalResponse,
    WorkspaceProposalSubmissionRequest,
    WorkspaceProposalSubmitRequest,
)
from trip_planner.app.services.auth import AuthenticatedUser, require_authenticated_user
from trip_planner.app.services.policy import WorkspacePolicyNotFoundError
from trip_planner.app.services.portal_receipt import refresh_workspace_portal_receipt
from trip_planner.app.services.proposal import (
    WorkspacePolicyMissingForSubmissionError,
    WorkspacePolicyStaleForSubmissionError,
    WorkspaceProposalHandoffNotReadyError,
    WorkspaceProposalHandoffStaleError,
    WorkspaceProposalNotFoundError,
    WorkspaceProposalRouteUnavailableError,
    WorkspaceProposalUnpricedError,
    get_workspace_proposal_payload,
    prepare_workspace_proposal_handoff,
    refresh_workspace_proposal_status,
    save_workspace_proposal_evaluation,
    save_workspace_proposal_follow_up,
    save_workspace_proposal_reoptimize,
    save_workspace_proposal_submission,
    submit_workspace_proposal_for_trip,
)
from trip_planner.integrations.tpp import TPPTransportError
from trip_planner.integrations.tpp.portal_handoff import (
    TPPPortalHandoffConfigurationError,
)
from trip_planner.integrations.tpp.portal_receipt_client import OwnerPortalReceiptClient
from trip_planner.persistence.db import get_db_session

router = APIRouter(tags=["proposal"])


def _fixture_response_enabled() -> bool:
    """Permit serialized TPP fixtures only in local development and test runs."""
    environment = os.getenv("TRIP_PLANNER_ENV", "local").strip().lower()
    return environment in {"local", "development", "dev", "test", "testing"} and (
        os.getenv("TRIP_PLANNER_ALLOW_FIXTURE_TPP_RESPONSES", "").strip().lower()
        in {
            "1",
            "true",
            "yes",
        }
    )


def _require_json_handoff(request: Request) -> None:
    """Accept only JSON without caller-supplied facts or routing in the URL."""
    media_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(status_code=415, detail="Prepare the portal handoff using JSON.")
    if request.query_params:
        raise HTTPException(
            status_code=422, detail="Prepare the portal handoff without query parameters."
        )


def _portal_receipt_client(request: Request) -> OwnerPortalReceiptClient | None:
    return getattr(request.app.state, "portal_receipt_client", None)


@router.get("/workspace/{trip_id}/proposal", response_model=WorkspaceProposalResponse)
def read_workspace_proposal(
    trip_id: str,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> WorkspaceProposalResponse:
    try:
        payload = get_workspace_proposal_payload(db_session, user=user, trip_id=trip_id)
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error,
            status_code=404,
            message="The requested workspace proposal was not found.",
        ) from error
    return WorkspaceProposalResponse.model_validate(payload)


@router.post(
    "/workspace/{trip_id}/proposal/handoff",
    response_model=WorkspaceProposalHandoffResponse | WorkspaceProposalReceiptHandoffResponse,
    dependencies=[Depends(_require_json_handoff)],
)
def prepare_workspace_proposal_portal_handoff(
    trip_id: str,
    _payload: WorkspaceProposalHandoffRequest,
    response: Response,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
    client: Annotated[OwnerPortalReceiptClient | None, Depends(_portal_receipt_client)] = None,
) -> WorkspaceProposalHandoffResponse | WorkspaceProposalReceiptHandoffResponse:
    try:
        result = prepare_workspace_proposal_handoff(
            db_session,
            user=user,
            trip_id=trip_id,
            client=client,
            traveler_answers=(
                _payload.traveler_answers.model_dump(exclude_none=True)
                if _payload.traveler_answers is not None
                else None
            ),
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error,
            status_code=404,
            message="The requested workspace proposal was not found.",
        ) from error
    except (WorkspaceProposalHandoffNotReadyError, WorkspaceProposalHandoffStaleError) as error:
        raise public_http_error(
            error,
            status_code=409,
            message=(
                "The saved proposal is not ready for an approver portal handoff. "
                "Run the policy check again."
            ),
        ) from error
    except TPPPortalHandoffConfigurationError as error:
        raise public_http_error(
            error,
            status_code=503,
            message="The approver portal handoff is not configured.",
        ) from error
    except TPPTransportError as error:
        raise public_http_error(
            error,
            status_code=error.status_code,
            message="The approver portal could not prepare the saved proposal.",
        ) from error
    except ValueError as error:
        raise public_http_error(
            error,
            status_code=422,
            message="The proposal cannot be handed to the approver portal yet.",
        ) from error
    # The short-lived form payload contains traveler facts and must not be cached.
    response.headers["Cache-Control"] = "no-store"
    if client is not None:
        return WorkspaceProposalReceiptHandoffResponse.model_validate(result)
    return WorkspaceProposalHandoffResponse.model_validate(result)


@router.post(
    "/workspace/{trip_id}/proposal/handoff/status",
    response_model=WorkspaceProposalResponse,
    dependencies=[Depends(_require_json_handoff)],
)
def refresh_workspace_proposal_portal_receipt(
    trip_id: str,
    request: Request,
    response: Response,
    _payload: WorkspaceProposalHandoffRequest,
    user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    db_session: Annotated[Session, Depends(get_db_session)],
) -> WorkspaceProposalResponse:
    try:
        result = refresh_workspace_portal_receipt(
            db_session,
            user=user,
            trip_id=trip_id,
            client=getattr(request.app.state, "portal_receipt_client", None),
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error, status_code=404, message="The requested workspace proposal was not found."
        ) from error
    except WorkspaceProposalHandoffNotReadyError as error:
        raise public_http_error(
            error, status_code=409, message="Prepare an owner-bound portal handoff first."
        ) from error
    response.headers["Cache-Control"] = "no-store"
    return WorkspaceProposalResponse.model_validate(result)


@router.post(
    "/workspace/{trip_id}/proposal/handoff/submit",
    response_model=WorkspaceProposalResponse,
    dependencies=[Depends(_require_json_handoff)],
)
def submit_reviewed_workspace_portal_handoff(
    trip_id: str,
    request: Request,
    response: Response,
    _payload: WorkspaceProposalHandoffRequest,
    user: Annotated[AuthenticatedUser, Depends(require_authenticated_user)],
    db_session: Annotated[Session, Depends(get_db_session)],
) -> WorkspaceProposalResponse:
    """Submit only the authenticated owner's saved binding, never a browser draft ID."""
    try:
        result = refresh_workspace_portal_receipt(
            db_session,
            user=user,
            trip_id=trip_id,
            client=getattr(request.app.state, "portal_receipt_client", None),
            submit=True,
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error, status_code=404, message="The requested workspace proposal was not found."
        ) from error
    except WorkspaceProposalHandoffNotReadyError as error:
        raise public_http_error(
            error, status_code=409, message="Prepare an owner-bound portal handoff first."
        ) from error
    response.headers["Cache-Control"] = "no-store"
    return WorkspaceProposalResponse.model_validate(result)


@router.put("/workspace/{trip_id}/proposal", response_model=WorkspaceProposalResponse)
def save_workspace_proposal(
    trip_id: str,
    payload: WorkspaceProposalSubmissionRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> WorkspaceProposalResponse:
    try:
        result = save_workspace_proposal_submission(
            db_session,
            user=user,
            trip_id=trip_id,
            proposal_payload=payload.proposal,
            request_payload=payload.request,
            response_payload=payload.response if _fixture_response_enabled() else None,
            proposal_version=payload.proposal_version,
            scenario_id=payload.scenario_id,
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error,
            status_code=404,
            message="The requested workspace proposal was not found.",
        ) from error
    except TPPTransportError as error:
        raise public_http_error(
            error,
            status_code=error.status_code,
            message="The proposal service could not complete the request.",
        ) from error
    except WorkspacePolicyMissingForSubmissionError as error:
        raise public_http_error(
            error,
            status_code=400,
            message="Sync this trip's travel policy before submitting for approval.",
        ) from error
    except WorkspacePolicyStaleForSubmissionError as error:
        raise public_http_error(
            error,
            status_code=409,
            message="Refresh this trip's travel policy before submitting for approval.",
        ) from error
    except WorkspaceProposalRouteUnavailableError as error:
        raise public_http_error(error, status_code=400, message=str(error)) from error
    except ValueError as error:
        raise public_http_error(
            error,
            status_code=400,
            message="The workspace proposal request was invalid.",
        ) from error
    return WorkspaceProposalResponse.model_validate(result)


@router.put("/workspace/{trip_id}/proposal/evaluation", response_model=WorkspaceProposalResponse)
def save_workspace_proposal_result(
    trip_id: str,
    payload: WorkspaceProposalEvaluationRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> WorkspaceProposalResponse:
    try:
        result = save_workspace_proposal_evaluation(
            db_session,
            user=user,
            trip_id=trip_id,
            request_payload=payload.request,
            response_payload=payload.response if _fixture_response_enabled() else None,
            proposal_version=payload.proposal_version,
            scenario_id=payload.scenario_id,
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error,
            status_code=404,
            message="The requested workspace proposal was not found.",
        ) from error
    except TPPTransportError as error:
        raise public_http_error(
            error,
            status_code=error.status_code,
            message="The proposal service could not complete the request.",
        ) from error
    except ValueError as error:
        raise public_http_error(
            error,
            status_code=400,
            message="The workspace proposal request was invalid.",
        ) from error
    return WorkspaceProposalResponse.model_validate(result)


@router.patch("/workspace/{trip_id}/proposal/follow-up", response_model=WorkspaceProposalResponse)
def save_workspace_proposal_follow_up_state(
    trip_id: str,
    payload: WorkspaceProposalFollowUpRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> WorkspaceProposalResponse:
    try:
        result = save_workspace_proposal_follow_up(
            db_session,
            user=user,
            trip_id=trip_id,
            status=payload.status,
            summary=payload.summary,
            title=payload.title,
            notes=payload.notes,
            selected_alternative=(
                payload.selected_alternative.model_dump(mode="python")
                if payload.selected_alternative is not None
                else None
            ),
            requested_exception=(
                payload.requested_exception.model_dump(mode="python")
                if payload.requested_exception is not None
                else None
            ),
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error,
            status_code=404,
            message="The requested workspace proposal was not found.",
        ) from error
    except ValueError as error:
        raise public_http_error(
            error,
            status_code=400,
            message="The workspace proposal request was invalid.",
        ) from error
    return WorkspaceProposalResponse.model_validate(result)


@router.post("/workspace/{trip_id}/proposal/refresh", response_model=WorkspaceProposalResponse)
def refresh_workspace_proposal(
    trip_id: str,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> WorkspaceProposalResponse:
    try:
        result = refresh_workspace_proposal_status(
            db_session,
            user=user,
            trip_id=trip_id,
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error,
            status_code=404,
            message="The requested workspace proposal was not found.",
        ) from error
    except TPPTransportError as error:
        raise public_http_error(
            error,
            status_code=error.status_code,
            message="The proposal service could not complete the request.",
        ) from error
    except ValueError as error:
        raise public_http_error(
            error,
            status_code=400,
            message="The workspace proposal request was invalid.",
        ) from error
    return WorkspaceProposalResponse.model_validate(result)


@router.post("/workspace/{trip_id}/proposal/reoptimize", response_model=WorkspaceProposalResponse)
def reoptimize_workspace_proposal(
    trip_id: str,
    payload: WorkspaceProposalReoptimizeRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> WorkspaceProposalResponse:
    try:
        result = save_workspace_proposal_reoptimize(
            db_session,
            user=user,
            trip_id=trip_id,
            comparable_refs=payload.comparable_refs,
            justification_refs=payload.justification_refs,
        )
    except WorkspaceProposalNotFoundError as error:
        raise public_http_error(
            error,
            status_code=404,
            message="The requested workspace proposal was not found.",
        ) from error
    except ValueError as error:
        raise public_http_error(
            error,
            status_code=400,
            message="The workspace proposal request was invalid.",
        ) from error
    return WorkspaceProposalResponse.model_validate(result)


@router.post("/workspace/{trip_id}/proposal/submit", response_model=WorkspaceProposalResponse)
def submit_workspace_proposal(
    trip_id: str,
    payload: WorkspaceProposalSubmitRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> WorkspaceProposalResponse:
    """Submit the planned trip to TPP for a policy verdict."""

    try:
        result = submit_workspace_proposal_for_trip(
            db_session, user=user, trip_id=trip_id, scenario_id=payload.scenario_id
        )
    except (WorkspaceProposalNotFoundError, WorkspacePolicyNotFoundError) as error:
        raise public_http_error(
            error, status_code=404, message="The requested trip was not found."
        ) from error
    except TPPTransportError as error:
        raise public_http_error(
            error,
            status_code=error.status_code,
            message="The policy service could not be reached, so nothing was submitted.",
        ) from error
    except WorkspacePolicyMissingForSubmissionError as error:
        raise public_http_error(
            error,
            status_code=400,
            message="Sync this trip's travel policy before submitting for approval.",
        ) from error
    except WorkspacePolicyStaleForSubmissionError as error:
        raise public_http_error(
            error,
            status_code=409,
            message="Refresh this trip's travel policy before submitting for approval.",
        ) from error
    except WorkspaceProposalUnpricedError as error:
        # Names what is missing and where to supply it; carries no user data.
        raise public_http_error(error, status_code=422, message=str(error)) from error
    except WorkspaceProposalRouteUnavailableError as error:
        raise public_http_error(error, status_code=400, message=str(error)) from error
    except ValueError as error:
        raise public_http_error(
            error, status_code=400, message="The workspace proposal request was invalid."
        ) from error
    return WorkspaceProposalResponse.model_validate(result)
