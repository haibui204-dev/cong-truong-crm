"""Pure payment-case policy checks ported from legacy #6 20489fa.

Approval and completion are distinct policy steps; duties rotate by state and
cannot be self-reviewed or reused by the same actor; final states are terminal.
The HTTP-level version race, history and ledger-neutrality checks live in
test_pilot_server.test_payment_case_steps_handoff_and_no_finance_side_effect.
"""
import sys
from pathlib import Path
import unittest

PILOT = Path(__file__).resolve().parent.parent / "pilot"
if str(PILOT) not in sys.path:
    sys.path.insert(0, str(PILOT))

import payment_flow as P

class PaymentPolicyTests(unittest.TestCase):
    def transition(self,state,role,actor="reviewer",**options):
        return P.transition(**{"state":state,"roles":{role},"author":"author","actor":actor,
                               "prior_actors":set(),"action":"advance","reason":"Căn cứ giả",**options})

    def test_approval_and_completion_are_distinct(self):
        start=P.INITIAL_STATE
        finance=self.transition(start,"technical_reviewer",actor="technical")
        approval=self.transition(finance,"finance_reviewer",actor="finance",prior_actors={"technical"})
        approved=self.transition(approval,"final_approver",actor="director",prior_actors={"technical","finance"})
        self.assertEqual((start,finance,approval,approved),("technical_review","finance_review","approval","approved"))
        self.assertEqual(self.transition(approved,"completion_recorder",actor="archive",
                                         prior_actors={"technical","finance","director"}),"completed")

    def test_wrong_role_self_review_or_actor_reuse(self):
        for extra in ({"actor":"author"},{"prior_actors":{"reviewer"}}):
            with self.assertRaises(P.TransitionError) as error:
                self.transition("approval","final_approver",**extra)
            self.assertEqual(error.exception.status,403)
        with self.assertRaises(P.TransitionError) as error:
            self.transition("technical_review","final_approver")
        self.assertEqual(error.exception.status,403)

    def test_returns_rejects_cancellation_and_terminal_state(self):
        self.assertEqual(self.transition("finance_review","finance_reviewer",action="return"),"returned")
        self.assertEqual(self.transition("approval","final_approver",action="reject"),"rejected")
        self.assertEqual(self.transition("technical_review","author",actor="author",action="cancel"),"cancelled")
        for state in ("completed","returned","rejected","cancelled"):
            with self.assertRaises(P.TransitionError) as error:
                self.transition(state,"completion_recorder")
            self.assertEqual(error.exception.status,409)
        with self.assertRaises(P.TransitionError):
            self.transition("approved","completion_recorder",action="return")

if __name__=="__main__":
    unittest.main()
