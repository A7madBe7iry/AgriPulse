import os
import sys
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether, HRFlowable
from reportlab.pdfgen import canvas

class NumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_footer(num_pages)
            canvas.Canvas.showPage(self)
        canvas.Canvas.save(self)

    def draw_footer(self, page_count):
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))
        # Header line
        self.setStrokeColor(colors.HexColor("#CBD5E1"))
        self.setLineWidth(0.5)
        self.line(54, 750, 558, 750)
        self.drawString(54, 755, "AgriPulse — Hardware Procurement & BOM Final Review")
        
        # Footer line
        self.line(54, 45, 558, 45)
        page_str = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(558, 32, page_str)
        self.drawString(54, 32, "AgriPulse Engineering Team • Hardware Procurement Specification")
        self.restoreState()

def build_pdf(filename):
    doc = SimpleDocTemplate(
        filename,
        pagesize=letter,
        leftMargin=54,
        rightMargin=54,
        topMargin=54,
        bottomMargin=54
    )

    styles = getSampleStyleSheet()
    
    title_style = ParagraphStyle(
        'DocTitle',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=18,
        leading=22,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4
    )

    subtitle_style = ParagraphStyle(
        'DocSubtitle',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=10,
        leading=14,
        textColor=colors.HexColor("#475569"),
        spaceAfter=12
    )

    h1_style = ParagraphStyle(
        'Heading1',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=12,
        leading=16,
        textColor=colors.HexColor("#1E3A8A"),
        spaceBefore=10,
        spaceAfter=6
    )

    body_style = ParagraphStyle(
        'Body',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#334155")
    )

    body_bold = ParagraphStyle(
        'BodyBold',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#0F172A")
    )

    callout_style = ParagraphStyle(
        'Callout',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#1E293B")
    )

    table_header = ParagraphStyle(
        'TH',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8.5,
        leading=11,
        textColor=colors.white
    )

    table_cell = ParagraphStyle(
        'TC',
        parent=styles['Normal'],
        fontName='Helvetica',
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#1E293B")
    )

    table_cell_bold = ParagraphStyle(
        'TCBold',
        parent=styles['Normal'],
        fontName='Helvetica-Bold',
        fontSize=8,
        leading=11,
        textColor=colors.HexColor("#0F172A")
    )

    elements = []

    # Title Banner
    elements.append(Paragraph("AgriPulse: Hardware Procurement & BOM Final Review", title_style))
    elements.append(Paragraph("Centrifugal Pump Test Rig Instrumentation • Vendor Quote Review & External Sourcing Plan", subtitle_style))
    elements.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#2563EB"), spaceAfter=10))

    # Executive Summary Card
    summary_html = """
    <b>EXECUTIVE SUMMARY & IMMEDIATE ACTIONS:</b><br/>
    • <b>Mecha-Tronx Quote (QT-EG-20261021-0001):</b> Approved for immediate order (Coverage: 90% of rig electronics).<br/>
    • <b>Vibration Substitution:</b> <b>Approve MPU6050 (125 EGP)</b> as drop-in I2C replacement for unavailable ADXL345.<br/>
    • <b>Current Sensor Note:</b> ACS712-20A in quote is acceptable with ADS1115 16-bit PGA gain; switch to 5A variant only if easily available.<br/>
    • <b>Critical Missing Items (Source Externally):</b> Analog Pressure Transducer (G1/4) from Ram/Future Electronics + 1/2" Ball Valve from plumbing store.
    """
    summary_table = Table([[Paragraph(summary_html, callout_style)]], colWidths=[504])
    summary_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#EFF6FF")),
        ('BOX', (0,0), (-1,-1), 1, colors.HexColor("#3B82F6")),
        ('TOPPADDING', (0,0), (-1,-1), 8),
        ('BOTTOMPADDING', (0,0), (-1,-1), 8),
        ('LEFTPADDING', (0,0), (-1,-1), 12),
        ('RIGHTPADDING', (0,0), (-1,-1), 12),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 10))

    # Section 1: Item-by-Item Review
    elements.append(Paragraph("1. BOM Verification & Component Action Matrix", h1_style))
    
    bom_data = [
        [
            Paragraph("Component & Spec", table_header),
            Paragraph("Quote Status", table_header),
            Paragraph("Action", table_header),
            Paragraph("Engineering Justification & AI Relevance", table_header)
        ],
        [
            Paragraph("<b>ESP32 DevKit</b><br/>38-Pin CP2102 Micro-USB", table_cell),
            Paragraph("Available (395 EGP)", table_cell),
            Paragraph("<b>BUY</b>", table_cell_bold),
            Paragraph("Edge controller: Samples sensors, runs debounce logic, streams JSON telemetry to backend.", table_cell)
        ],
        [
            Paragraph("<b>ADS1115 16-Bit ADC</b><br/>4-Ch I2C with PGA", table_cell),
            Paragraph("Available (275 EGP)", table_cell),
            Paragraph("<b>BUY</b>", table_cell_bold),
            Paragraph("Critical: Overcomes ESP32 ADC non-linearity. Provides precision 16-bit digitization for current & pressure.", table_cell)
        ],
        [
            Paragraph("<b>DS18B20 Temp Probe</b><br/>IP67 Waterproof 1m cable", table_cell),
            Paragraph("Available (75 EGP)", table_cell),
            Paragraph("<b>BUY</b>", table_cell_bold),
            Paragraph("Monitors motor bearing surface temp (°C) via 1-Wire. (4.7k resistor in quote is pull-up).", table_cell)
        ],
        [
            Paragraph("<b>YF-S201B Flow Sensor</b><br/>Hall-effect G1/2 (1-30 L/min)", table_cell),
            Paragraph("Available (200 EGP)", table_cell),
            Paragraph("<b>BUY</b>", table_cell_bold),
            Paragraph("Measures instantaneous discharge flow rate (sensor_28). Key indicator for hydraulic cavitation.", table_cell)
        ],
        [
            Paragraph("<b>AD20P-1230C 12V Pump</b><br/>Brushless Submersible 240L/h", table_cell),
            Paragraph("Available (290 EGP)", table_cell),
            Paragraph("<b>BUY</b>", table_cell_bold),
            Paragraph("Safe, non-hazardous closed-loop hydraulic rig for continuous testing and fault injection.", table_cell)
        ],
        [
            Paragraph("<b>12V 5A PSU + LM2596</b><br/>60W Industrial + Step-Down", table_cell),
            Paragraph("Available (325 EGP)", table_cell),
            Paragraph("<b>BUY</b>", table_cell_bold),
            Paragraph("Isolated dual rail: 12V high-current for pump, regulated 5V for ESP32 and sensitive sensors.", table_cell)
        ],
        [
            Paragraph("<b>ACS712 Current Module</b><br/>AC/DC Range 20A", table_cell),
            Paragraph("Available (90 EGP)", table_cell),
            Paragraph("<b>BUY (or 5A)</b>", table_cell_bold),
            Paragraph("Pump draws ~0.45A. 20A has 100mV/A; acceptable with ADS1115 gain. Switch to 5A only if vendor has it.", table_cell)
        ],
        [
            Paragraph("<b>MPU6050 (Vibration)</b><br/>3-Axis Accel + Gyro (I2C)", table_cell),
            Paragraph("Vendor Offer (125 EGP)", table_cell),
            Paragraph("<b>ACCEPT</b>", table_cell_bold),
            Paragraph("Excellent drop-in substitute for unavailable ADXL345. Measures radial vibration for coupling misalignment.", table_cell)
        ],
        [
            Paragraph("<b>Pressure Transducer</b><br/>G1/4 Analog 0-0.5 / 0-1.2 MPa", table_cell),
            Paragraph("Out of Stock (0 EGP)", table_cell),
            Paragraph("<b>BUY EXT.</b>", table_cell_bold),
            Paragraph("<b>MANDATORY:</b> Required to compute suction/discharge differential for Cavitation & Clogging detection.", table_cell)
        ],
        [
            Paragraph("<b>Ball Valve 1/2 Inch</b><br/>Manual flow restrictor", table_cell),
            Paragraph("Out of Stock (0 EGP)", table_cell),
            Paragraph("<b>BUY EXT.</b>", table_cell_bold),
            Paragraph("Manual fault-injection mechanism: Throttling valve simulates discharge line blockage / clogging.", table_cell)
        ]
    ]

    t = Table(bom_data, colWidths=[120, 85, 65, 234])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#1E3A8A")),
        ('ALIGN', (0,0), (-1,-1), 'LEFT'),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CBD5E1")),
        ('TOPPADDING', (0,0), (-1,-1), 4),
        ('BOTTOMPADDING', (0,0), (-1,-1), 4),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor("#F8FAFC")]),
    ]))
    elements.append(t)
    elements.append(Spacer(1, 10))

    # Section 2: Procurement Plan
    elements.append(Paragraph("2. Procurement Sources & Step-by-Step Execution", h1_style))

    plan_data = [
        [
            Paragraph("Source / Vendor", table_header),
            Paragraph("Items to Order", table_header),
            Paragraph("Est. Cost", table_header),
            Paragraph("Action Details", table_header)
        ],
        [
            Paragraph("<b>Mecha-Tronx Online</b><br/>Quote QT-EG-20261021-0001", table_cell),
            Paragraph("• All available cart items (11 pcs)<br/>• Add MPU6050 module (125 EGP)<br/>• (Optional) Swap ACS712 to 5A", table_cell),
            Paragraph("~1,814 EGP", table_cell_bold),
            Paragraph("Confirm quote directly on portal. Do not remove ADS1115 or LM2596.", table_cell)
        ],
        [
            Paragraph("<b>Ram Electronics / Future</b><br/>(Local Electronics)", table_cell),
            Paragraph("• 1x Analog Pressure Transducer G1/4 (0-0.5 or 0-1.2 MPa, 5V)", table_cell),
            Paragraph("~180-220 EGP", table_cell_bold),
            Paragraph("Search: 'سنسور ضغط مياه تناظري G1/4'. Essential for hydraulic failure modes.", table_cell)
        ],
        [
            Paragraph("<b>Local Plumbing Store</b><br/>(محل سباكة وحدايد)", table_cell),
            Paragraph("• 1x Ball Valve 1/2\" brass/PVC<br/>• 1.5m clear hose (1/2\" / 8mm)<br/>• 4x Stainless hose clamps", table_cell),
            Paragraph("~80-110 EGP", table_cell_bold),
            Paragraph("Much cheaper and sturdier than electronics shops. Enables closed-loop recirculation.", table_cell)
        ]
    ]

    t_plan = Table(plan_data, colWidths=[120, 160, 75, 149])
    t_plan.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor("#0F766E")),
        ('ALIGN', (0,0), (-1,-1), 'LEFT'),
        ('VALIGN', (0,0), (-1,-1), 'MIDDLE'),
        ('GRID', (0,0), (-1,-1), 0.5, colors.HexColor("#CBD5E1")),
        ('TOPPADDING', (0,0), (-1,-1), 5),
        ('BOTTOMPADDING', (0,0), (-1,-1), 5),
        ('ROWBACKGROUNDS', (0,1), (-1,-1), [colors.white, colors.HexColor("#F0FDFA")]),
    ]))
    elements.append(t_plan)
    elements.append(Spacer(1, 10))

    # Section 3: Pre-Assembly Readiness Checklist
    elements.append(Paragraph("3. Pre-Assembly Lab Readiness Checklist", h1_style))
    checklist_text = """
    Before powering the test rig, ensure the following workshop materials are available:<br/>
    [ ] <b>Micro-USB Data Cable:</b> Must support serial data transfer (not charging-only) for ESP32 firmware flashing.<br/>
    [ ] <b>Jumper Wires Pack:</b> At least 20x Male-to-Female (sensor-to-breadboard) and 10x Male-to-Male jumpers.<br/>
    [ ] <b>Water Reservoir:</b> 5 to 10 Litre plastic bucket / tank to submerge the AD20P pump and capture return loop.<br/>
    [ ] <b>Multimeter:</b> Calibrate LM2596 trimpot to output exactly 5.05V DC before connecting to ESP32 Vin pin.<br/>
    [ ] <b>Software Integration:</b> AgriPulse backend already implements the <code>mode: 'prototype'</code> relative Z-scaler.
    """
    chk_table = Table([[Paragraph(checklist_text, callout_style)]], colWidths=[504])
    chk_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#F8FAFC")),
        ('BOX', (0,0), (-1,-1), 1, colors.HexColor("#94A3B8")),
        ('TOPPADDING', (0,0), (-1,-1), 6),
        ('BOTTOMPADDING', (0,0), (-1,-1), 6),
        ('LEFTPADDING', (0,0), (-1,-1), 10),
        ('RIGHTPADDING', (0,0), (-1,-1), 10),
    ]))
    elements.append(chk_table)

    doc.build(elements, canvasmaker=NumberedCanvas)
    print(f"PDF successfully built: {filename}")

if __name__ == "__main__":
    out_pdf = os.path.join("docs", "Hardware_Procurement_Final_Report.pdf")
    build_pdf(out_pdf)
