"""Render an internal, printable case record from the stored review and audit history."""
import json
from datetime import datetime, timezone
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

NAVY = "#16273D"
MUTED = "#506177"
TEAL = "#066B65"
WIDTH, HEIGHT = A4


def clean(text):
    return str(text or "—").replace("₹", "INR ").replace("→", "to").replace("\x00", "")


class Record:
    def __init__(self, ref):
        self.ref = ref
        self.buffer = BytesIO()
        self.canvas = Canvas(self.buffer, pagesize=A4)
        self.canvas.setTitle(f"SafeFlow case {ref}")
        self.canvas.setAuthor("SafeFlow")
        self.page()

    def text(self, x, y, text, size=10, color=NAVY, bold=False):
        self.canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        self.canvas.setFillColor(HexColor(color))
        self.canvas.drawString(x, y, clean(text))

    def page(self):
        self.canvas.setFillColor(HexColor(NAVY))
        self.canvas.rect(0, HEIGHT-70, WIDTH, 70, stroke=0, fill=1)
        self.text(42, HEIGHT-43, "SafeFlow", 20, "#FFFFFF", True)
        self.text(WIDTH-207, HEIGHT-40, "CASE REVIEW    /    INTERNAL", 10, "#B0E6DA", True)
        self.canvas.setStrokeColor(HexColor("#DCE4EB"))
        self.canvas.line(42, 50, WIDTH-42, 50)
        self.text(42, 32, self.ref, 9, MUTED)
        self.text(WIDTH-95, 32, f"Page {self.canvas.getPageNumber()}", 9, MUTED)
        self.y = HEIGHT - 105

    def space(self, required):
        if self.y - required < 54:
            self.canvas.showPage()
            self.page()

    def section(self, heading):
        self.space(65)
        self.y -= 12
        self.text(42, self.y, heading.upper(), 10, TEAL, True)
        self.y -= 20

    def content(self, body, label=None):
        x = 176 if label else 42
        width = WIDTH - x - 44
        self.space(20)
        if label:
            self.text(42, self.y, label, 10, MUTED, True)
        for line in simpleSplit(clean(body), "Helvetica", 10, width) or ["—"]:
            while line:
                length = len(line)
                while length > 1 and self.canvas.stringWidth(line[:length], "Helvetica", 10) > width:
                    length = max(1, min(length-1, int(length * width / self.canvas.stringWidth(line[:length], "Helvetica", 10))))
                self.space(15)
                self.text(x, self.y, line[:length])
                line = line[length:]
                self.y -= 14
        self.y -= 5

    def finish(self):
        self.canvas.save()
        return self.buffer.getvalue()


def render_case(conn, case):
    from routers.graph import build_case_graph
    ref = case["case_id"]
    tx = dict(conn.execute("SELECT * FROM transactions WHERE transaction_id=?", (case["transaction_id"],)).fetchone())
    stored = conn.execute("SELECT payload FROM case_scoring WHERE case_id=?", (ref,)).fetchone()
    score = json.loads(stored[0]) if stored else {}
    graph = build_case_graph(conn, tx, ref)
    report = Record(ref)
    report.text(42, report.y, "Investigation record", 21, NAVY, True)
    report.y -= 21
    report.text(42, report.y, f"{ref}   /   Exported {datetime.now(timezone.utc):%d %b %Y, %H:%M UTC}", 10, MUTED)
    report.y -= 12
    report.section("Payment")
    report.content(f"{tx['transaction_id']}    ·    {tx['timestamp']}", "Reference")
    report.content(f"INR {tx['amount']:,.2f}    ·    {tx['channel']}", "Amount")
    report.content(f"{tx['sender_account']}   to   {tx['receiver_account']}", "Accounts")
    report.section("Review")
    report.content(f"{case['status']}    ·    {case['analyst_decision'] or 'No decision recorded'}", "Status")
    report.content(f"{case['risk_score']}/100    ·    {case['risk_band']}", "Case priority")
    report.content(f"{score['ml_risk_score']}/100" if score.get("ml_risk_score") is not None else "No stored score", "Model score")
    report.content(graph["network_risk"], "Network risk")
    for note in dict.fromkeys(score.get("signals", []) + score.get("rule_adjustments", [])):
        report.content(note, "Review signal")
    if case["analyst_notes"]:
        report.content(case["analyst_notes"], "Reviewer notes")
    if case["investigation_report"]:
        report.section("Summary")
        report.content(case["investigation_report"])
    if graph["insider_alerts"]:
        report.section("Employee activity requiring review")
        for alert in graph["insider_alerts"]:
            report.content(alert["explanation"], alert["severity"])
    report.section("Activity timeline")
    for item in graph["activity_timeline"]:
        report.content(f"{item['ts']}  ·  {item['ref']}  ·  {item.get('actor') or 'Payment'}")
        report.content(item["detail"], "Event")
    report.section("Case history")
    for item in conn.execute("SELECT * FROM audit_log WHERE case_id=? ORDER BY log_id", (ref,)):
        report.content(f"{item['timestamp']}  ·  {item['actor']}  ·  {item['action']}")
    report.section("Internal review copy")
    report.content("Check the source records before taking action. This document is a draft.")
    return report.finish()
