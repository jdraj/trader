"""A stand-in for Moomoo's OpenD that speaks its network protocol, so the real client library can be tested without an account."""
import hashlib
import importlib
import socket
import struct
import threading

HEAD = "<1s1sI2B2I20s8s"
NAMES = {1001: "InitConnect", 1002: "GetGlobalState", 1004: "KeepAlive", 2001: "Trd_GetAccList", 2008: "Trd_SubAccPush", 2101: "Trd_GetFunds",
         2102: "Trd_GetPositionList", 2201: "Trd_GetOrderList", 2202: "Trd_PlaceOrder", 2205: "Trd_ModifyOrder", 2221: "Trd_GetHistoryOrderList", 2225: "Trd_GetOrderFee",
         3103: "Qot_RequestHistoryKL", 3203: "Qot_GetSecuritySnapshot"}
PAPER, PAPER_OPTIONS, REAL = 111, 222, 18446744073709551000  # real ids don't fit in a JavaScript number
STOP = 10


class FakeOpenD:
    def __init__(self):
        from moomoo.common.pb import Trd_Common_pb2 as common
        self.common = common
        self.orders, self.positions, self.placed = [], [], []
        self.options, self.history, self.history_error = False, {}, None  # code: (time, price)
        self.spans = []  # which days were asked for
        self.worth, self.shorts = 9000, set()  # the account's value, and codes held short
        self.quotes, self.asked = {}, 0  # code: price now and at the close before
        self.locked, self.reject, self.lose_reply, self.fill = False, None, False, True
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port, self.clients = self.server.getsockname()[1], []
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.server.close()
        for c in self.clients:
            c.close()

    def _accept(self):
        while True:
            try:
                c, _ = self.server.accept()
            except OSError:
                return
            self.clients.append(c)
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c):
        f = c.makefile("rb")
        size = struct.calcsize(HEAD)
        try:
            while head := f.read(size):
                _, _, proto, fmt, ver, serial, length, _, _ = struct.unpack(HEAD, head)
                body = f.read(length)
                pb = importlib.import_module(f"moomoo.common.pb.{NAMES[proto]}_pb2")
                req, rsp = pb.Request.FromString(body), pb.Response(retType=0, retMsg="")
                if self.answer(NAMES[proto], req.c2s, rsp) is False:
                    continue
                out = rsp.SerializeToString()
                c.sendall(struct.pack(HEAD, b"F", b"T", proto, fmt, ver, serial, len(out), hashlib.sha1(out).digest(), bytes(8)) + out)
        except (OSError, ValueError):
            pass

    @staticmethod
    def basic(security, price, before):
        from moomoo.common.pb import Qot_GetSecuritySnapshot_pb2 as snapshot
        b = snapshot.SnapshotBasicData(security=security, type=3, isSuspend=False, listTime="1980-12-12", lotSize=1, priceSpread=0.01, updateTime="2024-03-05 10:00:00",
                                       highPrice=price, openPrice=price, lowPrice=price, lastClosePrice=before, curPrice=price, volume=int(price * 100), turnover=1, turnoverRate=1)
        return b

    def take(self, code, qty):
        """Shares leave the account."""
        for i, (c, market, have) in enumerate(self.positions):
            if c == code and qty > 0:
                self.positions[i] = (c, market, have - min(have, qty))
                qty -= min(have, qty)
        self.positions = [p for p in self.positions if p[2] > 0]

    def stop_fills(self, price, qty=None):
        """The open stop order sells, all or a part."""
        o = next(o for o, _ in self.orders if o.orderType == STOP and o.orderStatus == 5)
        o.fillQty, o.fillAvgPrice, o.orderStatus = qty or o.qty, price, 11 if not qty else 14
        self.take(o.code, o.fillQty)

    def _error(self, rsp, text):
        rsp.retType, rsp.retMsg = -1, text

    def answer(self, name, q, rsp):
        s, C = rsp.s2c, self.common
        if name == "InitConnect":
            s.serverVer, s.loginUserID, s.connID, s.connAESKey, s.keepAliveInterval = 1013, 1, 1, "0" * 16, 10
        elif name == "KeepAlive":
            s.time = 1
        elif name == "Trd_GetAccList":
            s.accList.add(trdEnv=0, accID=PAPER, trdMarketAuthList=[C.TrdMarket_US], accType=1, accStatus=0, simAccType=C.SimAccType_Stock)
            if self.options:
                s.accList.add(trdEnv=0, accID=PAPER_OPTIONS, trdMarketAuthList=[C.TrdMarket_US], accType=2, accStatus=0, simAccType=C.SimAccType_Option)
            s.accList.add(trdEnv=1, accID=REAL, trdMarketAuthList=[C.TrdMarket_HK, C.TrdMarket_US, C.TrdMarket_MY], accType=2, accStatus=0,
                          uniCardNum="1001000000004321", securityFirm=C.SecurityFirm_FutuMY)
        elif name == "Qot_GetSecuritySnapshot":
            self.asked += 1
            codes = [x.security.code if hasattr(x, "security") else x.code for x in q.securityList]
            if any(x.market != 11 for x in q.securityList) or not self.quotes:
                return self._error(rsp, "No right to get the quote")
            if any(x not in self.quotes and x != "AAPL" for x in codes):
                return self._error(rsp, "Unknown stock")
            for x in q.securityList:
                price, before = self.quotes[x.code]
                one = s.snapshotList.add()
                one.basic.MergeFrom(self.basic(x, price, before))
                if len(x.code) > 9:  # an option
                    one.basic.bidPrice, one.basic.askPrice = price - 0.1, price + 0.1
        elif name == "Qot_RequestHistoryKL":
            if self.history_error or q.security.code not in self.history:
                return self._error(rsp, self.history_error or "No right to get the quote")
            s.security.CopyFrom(q.security)
            for at, p in self.history[q.security.code]:
                s.klList.add(time=at, isBlank=False, highPrice=p + 1, openPrice=p, lowPrice=p - 1, closePrice=p, lastClosePrice=p, volume=1000, turnover=1, turnoverRate=1, pe=1, changeRate=0, timestamp=0)
        elif name.startswith("Trd_"):
            if name == "Trd_SubAccPush":
                return s.SetInParent()
            s.header.CopyFrom(q.header)
            real = q.header.trdEnv == 1
            if name == "Trd_GetFunds":
                f = s.funds
                f.power, f.totalAssets, f.cash, f.marketVal, f.frozenCash, f.debtCash, f.avlWithdrawalCash = 5000, self.worth, 5000, 4000, 0, 0, 5000
                f.currency = q.currency
            elif name == "Trd_GetPositionList":
                for code, market, qty in self.positions:
                    price = self.quotes.get(code, (110,))[0]
                    s.positionList.add(positionID=1, positionSide=1 if code in self.shorts else 0, code=code, name=code, qty=qty, canSellQty=qty, price=price, costPrice=100, val=qty * price,
                                       plVal=qty * (price - 100), averageCostPrice=100, unrealizedPL=qty * (price - 100), currency={71: 8}.get(market, 2), secMarket=market)
            elif name in ("Trd_GetOrderList", "Trd_GetHistoryOrderList"):
                wanted = list(q.filterConditions.orderIDExList)
                s.orderList.extend(o for o, r in self.orders if r == real and (not wanted or o.orderIDEx in wanted))
                if name == "Trd_GetHistoryOrderList":
                    self.spans.append((q.filterConditions.beginTime, q.filterConditions.endTime))
                    for o in [o for o in s.orderList if not q.filterConditions.beginTime <= o.createTime <= q.filterConditions.endTime]:
                        s.orderList.remove(o)
            elif name == "Trd_GetOrderFee":
                for x in q.orderIdExList:
                    s.orderFeeList.add(orderIDEx=x, feeAmount=1.5)
            elif name == "Trd_PlaceOrder":
                if real and self.locked:
                    return self._error(rsp, "This account requires an unlock before trading")
                if self.reject:
                    return self._error(rsp, self.reject)
                self.placed.append(q)
                n = len(self.placed)
                done = self.fill and q.orderType != STOP
                self.orders.append((C.Order(trdSide=q.trdSide, orderType=q.orderType, orderStatus=11 if done else 5, orderID=n, orderIDEx=f"X{n}", code=q.code,
                                            name=q.code, qty=q.qty, price=q.price, createTime="2026-01-02 10:00:00", updateTime="2026-01-02 10:00:00",
                                            fillQty=q.qty if done else 0, fillAvgPrice=q.price if done else 0, remark=q.remark, auxPrice=q.auxPrice,
                                            secMarket=q.secMarket, currency=2, trdMarket=q.header.trdMarket), real))
                if done and q.trdSide == 1:
                    self.positions.append((q.code, q.secMarket, q.qty))
                if done and q.trdSide == 2:
                    self.take(q.code, q.qty)
                if self.lose_reply:
                    return False
                s.orderID, s.orderIDEx = n, f"X{n}"
            elif name == "Trd_ModifyOrder":
                for o, _ in self.orders:
                    if o.orderIDEx == q.orderIDEx:
                        o.orderStatus = 15
                s.orderID, s.orderIDEx = 0, q.orderIDEx


def byhand(opend, side, code, qty, price, at="2024-03-06 10:00:00", open=False, real=True):
    """An order the user placed in Moomoo's own app."""
    C, n = opend.common, f"H{len(opend.orders)}"
    opend.orders.append((C.Order(trdSide={"BUY": 1, "SELL": 2}[side], orderType=1, orderStatus=5 if open else 11, orderID=900 + len(opend.orders), orderIDEx=n, code=code, name=code, qty=qty, price=price,
                                 createTime=at, updateTime=at, fillQty=0 if open else qty, fillAvgPrice=0 if open else price, secMarket=2, currency=2, trdMarket=2), real))
    return opend.orders[-1][0]
