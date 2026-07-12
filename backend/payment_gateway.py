"""FR-B3 · Payment gateway extension point — intentionally unimplemented.

Doc B FR-B3 explicit decision: "MVP 阶段不接真实支付，管理员核准即视为开通，
预留支付网关接口（不实现，只留扩展点）". `PaymentGateway.charge` is that
extension point. Nothing in this iteration calls it — `POST
/api/orders/{id}/approve` moves an order straight from `created` to
`provisioned` on admin action alone (see `db.approve_order`). Wiring a real
gateway later means: implement `charge()` against whatever provider is
chosen, then call it from the approve flow *before* flipping the order to
`provisioned` (and handle its failure by leaving the order in `created`
rather than silently provisioning on a failed charge) — no order-state-
machine changes required, per the Doc B AC ("后续接入真实支付不需要改动订单
状态机").
"""
from __future__ import annotations

from typing import Any


class PaymentGateway:
    """Stub. `charge` is the single integration point a real gateway
    (Stripe / 支付宝 / 微信支付 / …) would implement."""

    def charge(self, order: Any) -> None:
        raise NotImplementedError(
            "PaymentGateway.charge is an unimplemented extension point (Doc B FR-B3: "
            "MVP 不接真实支付). Orders are provisioned by admin approval alone "
            "(see db.approve_order) — no code path calls this yet."
        )
