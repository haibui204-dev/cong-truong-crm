"""Pure policy for the synthetic multi-step project-payment case."""
STEPS = (
    ("technical_review", "technical_reviewer", "finance_review"),
    ("finance_review", "finance_reviewer", "approval"),
    ("approval", "final_approver", "approved"),
    ("approved", "completion_recorder", "completed"),
)
ROLE_FOR_STATE = {state: role for state, role, _ in STEPS}
NEXT_STATE = {state: nxt for state, _, nxt in STEPS}
INITIAL_STATE = STEPS[0][0]
FINAL = frozenset({"completed", "returned", "rejected", "cancelled"})

class TransitionError(ValueError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)

def transition(*, state, roles, author, actor, prior_actors, action, reason):
    """Return the next state. Caller must persist the transition and history atomically."""
    if state in FINAL or state not in ROLE_FOR_STATE:
        raise TransitionError(409,"Hồ sơ không còn ở bước xử lý.")
    if not isinstance(action,str) or action not in ("advance","return","reject","cancel"):
        raise TransitionError(400,"Hành động không hợp lệ.")
    if not isinstance(reason,str) or not reason.strip() or len(reason.strip())>1000 or "\x00" in reason:
        raise TransitionError(400,"Cần lý do hoặc ghi chú hợp lệ.")
    if action=="cancel":
        if state!=INITIAL_STATE or actor!=author:
            raise TransitionError(403,"Chỉ người lập được hủy trước khi có xử lý.")
        return "cancelled"
    if ROLE_FOR_STATE[state] not in roles or actor==author or actor in prior_actors:
        raise TransitionError(403,"Cần người khác có đúng vai trò của bước đang chờ.")
    if action=="return" and state in (INITIAL_STATE,"finance_review","approval"):
        return "returned"
    if action=="reject" and state=="approval":
        return "rejected"
    if action=="advance":
        return NEXT_STATE[state]
    raise TransitionError(409,"Hành động không hợp lệ ở bước này.")
