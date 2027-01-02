from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from trip_planner.app.routes.errors import public_http_error
from trip_planner.app.schemas.budget import (
    ActualSpendEventUpsertRequest,
    BudgetPlanUpsertRequest,
    BudgetWorkspaceResponse,
)
from trip_planner.app.services.auth import AuthenticatedUser, require_authenticated_user
from trip_planner.app.services.budget import (
    UNSET_BUDGET_REVISION,
    WorkspaceBudgetNotFoundError,
    WorkspaceBudgetPlanCurrencyMismatchError,
    WorkspaceBudgetRevisionConflictError,
    WorkspaceBudgetVariantInUseError,
    get_workspace_budget_payload,
    record_workspace_spend_event,
    update_workspace_spend_event,
    upsert_workspace_budget_plan,
)
from trip_planner.persistence.db import get_db_session

router = APIRouter(tags=["budget"])


async def budget_currency_conflict_response(_request: Request, error: Exception) -> JSONResponse:
    http_error = public_http_error(
        error,
        status_code=409,
        message="Recorded spend currencies conflict with the workspace budget currency.",
    )
    return JSONResponse(status_code=http_error.status_code, content={"detail": http_error.detail})


@router.get("/workspace/{trip_id}/budget", response_model=BudgetWorkspaceResponse)
def read_workspace_budget(
    trip_id: str,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> BudgetWorkspaceResponse:
    try:
        payload = get_workspace_budget_payload(db_session, user=user, trip_id=trip_id)
    except WorkspaceBudgetNotFoundError as error:
        raise public_http_error(
            error, status_code=404, message="The requested workspace budget was not found."
        ) from error
    return BudgetWorkspaceResponse.model_validate(payload)


@router.put("/workspace/{trip_id}/budget", response_model=BudgetWorkspaceResponse)
def save_workspace_budget(
    trip_id: str,
    payload: BudgetPlanUpsertRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> BudgetWorkspaceResponse:
    expected_updated_at = (
        payload.expected_updated_at
        if "expected_updated_at" in payload.model_fields_set
        else UNSET_BUDGET_REVISION
    )
    try:
        result = upsert_workspace_budget_plan(
            db_session,
            user=user,
            trip_id=trip_id,
            title=payload.title,
            currency=payload.currency,
            current_scenario_budget_id=payload.current_scenario_budget_id,
            tags=payload.tags,
            notes=payload.notes,
            scenario_budgets=[item.model_dump() for item in payload.scenario_budgets],
            summary=payload.summary,
            expected_updated_at=expected_updated_at,
        )
    except WorkspaceBudgetNotFoundError as error:
        raise public_http_error(
            error, status_code=404, message="The requested workspace budget was not found."
        ) from error
    except WorkspaceBudgetRevisionConflictError as error:
        raise public_http_error(
            error,
            status_code=409,
            message=(
                "The workspace budget changed since it was loaded. "
                "Refresh and review the latest budget before saving."
            ),
        ) from error
    except WorkspaceBudgetVariantInUseError as error:
        raise public_http_error(
            error,
            status_code=409,
            message="A budget variant with recorded spend cannot be removed from the budget plan.",
        ) from error
    except WorkspaceBudgetPlanCurrencyMismatchError as error:
        raise public_http_error(
            error,
            status_code=422,
            message="The budget plan currency must match all recorded spend currencies.",
        ) from error
    except ValueError as error:
        status_code = 422 if "must be finite" in str(error) else 400
        raise public_http_error(
            error, status_code=status_code, message="The workspace budget request was invalid."
        ) from error
    return BudgetWorkspaceResponse.model_validate(result)


@router.post("/workspace/{trip_id}/budget/spend-events", response_model=BudgetWorkspaceResponse)
def create_workspace_spend_event(
    trip_id: str,
    payload: ActualSpendEventUpsertRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> BudgetWorkspaceResponse:
    try:
        result = record_workspace_spend_event(
            db_session,
            user=user,
            trip_id=trip_id,
            category_key=payload.category_key,
            amount=payload.amount,
            currency=payload.currency,
            occurred_at=payload.occurred_at,
            source_kind=payload.source_kind,
            source_context=payload.source_context,
            scenario_budget_id=payload.scenario_budget_id,
            saved_scenario_id=payload.saved_scenario_id,
            merchant_name=payload.merchant_name,
            source_ref=payload.source_ref,
            notes=payload.notes,
        )
    except WorkspaceBudgetNotFoundError as error:
        raise public_http_error(
            error, status_code=404, message="The requested workspace budget was not found."
        ) from error
    except ValueError as error:
        status_code = 422 if "must be finite" in str(error) else 400
        raise public_http_error(
            error, status_code=status_code, message="The workspace budget request was invalid."
        ) from error
    return BudgetWorkspaceResponse.model_validate(result)


@router.patch(
    "/workspace/{trip_id}/budget/spend-events/{spend_event_id}",
    response_model=BudgetWorkspaceResponse,
)
def patch_workspace_spend_event(
    trip_id: str,
    spend_event_id: str,
    payload: ActualSpendEventUpsertRequest,
    user: AuthenticatedUser = Depends(require_authenticated_user),
    db_session: Session = Depends(get_db_session),
) -> BudgetWorkspaceResponse:
    try:
        result = update_workspace_spend_event(
            db_session,
            user=user,
            trip_id=trip_id,
            spend_event_id=spend_event_id,
            category_key=payload.category_key,
            amount=payload.amount,
            currency=payload.currency,
            occurred_at=payload.occurred_at,
            source_kind=payload.source_kind,
            source_context=payload.source_context,
            scenario_budget_id=payload.scenario_budget_id,
            saved_scenario_id=payload.saved_scenario_id,
            merchant_name=payload.merchant_name,
            source_ref=payload.source_ref,
            notes=payload.notes,
        )
    except WorkspaceBudgetNotFoundError as error:
        raise public_http_error(
            error, status_code=404, message="The requested workspace budget was not found."
        ) from error
    except ValueError as error:
        status_code = 422 if "must be finite" in str(error) else 400
        raise public_http_error(
            error, status_code=status_code, message="The workspace budget request was invalid."
        ) from error
    return BudgetWorkspaceResponse.model_validate(result)
