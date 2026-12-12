"""Explicit, immutable policy for a disposable one-project Claims harness.

The fixture owner supplies synthetic person IDs and every synthetic account
alias upfront. The in-memory map is not a production identity or backfill.
Never reopen a retained database with a differently assigned map.
"""
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from .material_requests import MaterialError


CLAIM_ACTION = MappingProxyType({
    "create": "prepare", "submit": "prepare", "amend": "prepare",
    "return": "review", "approve": "review",
})
CAPABILITIES = frozenset({"read", "prepare", "review", "receipt"})


@dataclass(frozen=True)
class Principal:
    person: UUID
    capabilities: frozenset[str]

    def __post_init__(self):
        if (not isinstance(self.person, UUID)
                or not isinstance(self.capabilities, frozenset)
                or not self.capabilities <= CAPABILITIES
                or "read" not in self.capabilities):
            raise ValueError("Supply an explicit synthetic person and Claims capabilities")


@dataclass(frozen=True, init=False)
class ClaimsPilot:
    workspace: UUID
    project: UUID
    principals: MappingProxyType

    def __init__(self, workspace, project, principals):
        principals = dict(principals)
        if (not isinstance(workspace, UUID) or not isinstance(project, UUID)
                or not principals or any(not isinstance(account, UUID)
                                         or type(principal) is not Principal
                                         for account, principal in principals.items())):
            raise ValueError("Supply one explicit synthetic project and its named accounts")
        object.__setattr__(self, "workspace", workspace)
        object.__setattr__(self, "project", project)
        object.__setattr__(self, "principals", MappingProxyType(principals))

    def require(self, scope, capability):
        principal = self.principals.get(scope.actor)
        if (scope.workspace, scope.project) != (self.workspace, self.project) or principal is None:
            raise MaterialError(404, "Claims not visible")
        if capability not in principal.capabilities:
            if capability == "receipt":
                raise MaterialError(404, "Receipt not visible")
            raise MaterialError(403, "Claims capability required")
        return principal

    def require_command(self, scope, action):
        self.require(scope, CLAIM_ACTION.get(action))

    def require_independent(self, scope, participants):
        reviewer = self.require(scope, "review")
        for account in participants:
            prior = self.principals.get(account)
            if prior is None:
                # Do not assume an unmapped prior actor is a different person.
                raise MaterialError(403, "Claims contributor identity unresolved")
            if prior.person == reviewer.person:
                raise MaterialError(403, "Independent claims reviewer required")
