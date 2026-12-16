# -*- coding: utf-8 -*-
"""订单 / 未读通知监控

每轮：拉「我的订单」+ WM 未读数
  · 上次还在、这次没了的订单 → 可能被买走（WFM 成交后订单会自动关闭消失）或自己在网页删了
  · 未读数增加 → 有新的私聊 / 通知
结果交给 app 的 notify 回调做托盘气泡 / 提示音 / 状态栏
"""
import time


class OrderWatcher:
    def __init__(self, get_orders, get_unread, interval=120):
        self.get_orders = get_orders
        self.get_unread = get_unread
        self.interval = interval
        self.known = None          # {order_id: order}；None=还没建立基线
        self.last_unread = None
        self.last_poll = 0.0
        self._busy = False

    def update_known(self, orders):
        """手动刷新/操作后同步基线，避免把自己删的单当成成交提醒"""
        self.known = {o.get("id"): o for o in (orders or []) if o.get("id")}

    def forget(self, oid):
        if self.known and oid in self.known:
            self.known.pop(oid, None)

    def reset(self):
        """重新登录后重置基线（下次轮询重新建立）"""
        self.known = None
        self.last_unread = None

    def poll(self):
        """轮询一次 → 事件列表 [("sold", order), ("unread", count)]

        登录过期会抛 api.AuthError，网络问题抛 RuntimeError（由调用方决定怎么显示）
        """
        if self._busy:
            return []
        self._busy = True
        try:
            orders = self.get_orders()
            cur = {o.get("id"): o for o in (orders or []) if o.get("id")}
            events = []
            if self.known is None:
                self.known = cur          # 第一次：只建基线，不提醒
            else:
                for oid, o in list(self.known.items()):
                    if oid not in cur:
                        events.append(("sold", o))
                self.known = cur
            try:
                unread = self.get_unread()
            except Exception:
                unread = None
            if unread is not None:
                if self.last_unread is not None and unread > self.last_unread:
                    events.append(("unread", unread))
                self.last_unread = unread
            self.last_poll = time.time()
            return events
        finally:
            self._busy = False
