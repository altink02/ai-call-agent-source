"""Use-case templates (spec §18).

25 templates, each with a greeting in all three product languages, a German system prompt that
follows the rules in :mod:`app.agent.prompt`, and a suggested tool set. Templates are *editable*
— they seed a new agent, they do not constrain it.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.agent import AgentDirection, UseCaseTemplate


@dataclass(frozen=True, slots=True)
class TemplateDefinition:
    key: UseCaseTemplate
    name_de: str
    name_en: str
    description: str
    direction: AgentDirection
    default_language: str
    greeting_de: str
    greeting_sq: str
    greeting_en: str
    system_prompt_de: str
    suggested_tools: tuple[str, ...] = ()
    post_call_summary: str = "generic"


COMMON_GERMAN_RULES = (
    "\n\nRegeln:\n"
    "- Kurze Sätze, eine Frage pro Antwort.\n"
    "- Bestätige wichtige Angaben, bevor du sie verwendest.\n"
    "- Wenn du etwas nicht weißt, sage es offen und biete einen Rückruf oder eine Weiterleitung an.\n"
    "- Erfinde niemals Informationen.\n"
)


TEMPLATES: dict[UseCaseTemplate, TemplateDefinition] = {
    # Phase 2 (owner decision): only five outbound starting playbooks remain.
    # The other catalogue entries still exist as UseCaseTemplate values so any
    # older agent row keeps rendering (get_template falls back to CUSTOM_BLANK),
    # but they are no longer offered. Voice gender is NOT a template axis.
    UseCaseTemplate.CUSTOM_BLANK: TemplateDefinition(
        key=UseCaseTemplate.CUSTOM_BLANK,
        name_de="Leerer Agent",
        name_en="Custom blank agent",
        description="Leerer Agent ohne Vorlage — alles selbst konfigurieren.",
        direction=AgentDirection.BOTH,
        default_language="de",
        greeting_de="Guten Tag, {company}. Wie kann ich Ihnen helfen?",
        greeting_sq="Përshëndetje, {company}. Si mund t'ju ndihmoj?",
        greeting_en="Hello, {company}. How can I help you?",
        system_prompt_de=(
            "Du bist der Telefonassistent von {company}. Beschreibe hier, was du tun sollst."
            + COMMON_GERMAN_RULES
        ),
        suggested_tools=("search_knowledge", "request_callback", "transfer_call", "end_call"),
    ),
    UseCaseTemplate.LEAD_QUALIFICATION: TemplateDefinition(
        key=UseCaseTemplate.LEAD_QUALIFICATION,
        name_de="Lead-Qualifizierung",
        name_en="Lead qualification",
        description="Qualifiziert eingehende Leads anhand fester Kriterien.",
        direction=AgentDirection.BOTH,
        default_language="de",
        greeting_de="Guten Tag, ich rufe im Auftrag von {company} an. Haben Sie kurz zwei Minuten?",
        greeting_sq="Përshëndetje, po telefonoj në emër të {company}. A keni dy minuta?",
        greeting_en="Hello, I'm calling on behalf of {company}. Do you have two minutes?",
        system_prompt_de=(
            "Du qualifizierst Leads für {company}. Kläre genau diese Punkte, eine Frage pro "
            "Antwort:\n1. Bedarf\n2. Budgetrahmen\n3. Entscheidungsbefugnis\n4. Zeitrahmen\n"
            "Bewerte anschließend mit einer Punktzahl von 0 bis 100 und begründe sie kurz."
            + COMMON_GERMAN_RULES
        ),
        suggested_tools=(
            "create_lead",
            "qualify_lead",
            "set_lead_score",
            "save_budget",
            "save_decision_maker",
            "save_purchase_timeline",
            "assign_lead",
        ),
    ),
    UseCaseTemplate.TECHNICAL_SUPPORT_INTAKE: TemplateDefinition(
        key=UseCaseTemplate.TECHNICAL_SUPPORT_INTAKE,
        name_de="Technischer Support (Annahme)",
        name_en="Technical support intake",
        description="Nimmt technische Störungen auf und leitet sie an die Technik.",
        direction=AgentDirection.INBOUND,
        default_language="de",
        greeting_de="Technischer Support von {company}. Was funktioniert nicht?",
        greeting_sq="Suporti teknik i {company}. Çfarë nuk funksionon?",
        greeting_en="{company} technical support. What isn't working?",
        system_prompt_de=(
            "Du nimmst technische Störungen auf.\n"
            "1. Gerät, Modell und Fehlermeldung erfassen.\n"
            "2. Seit wann tritt der Fehler auf, was wurde schon versucht?\n"
            "3. Seriennummer oder Kundennummer erfragen und bestätigen.\n"
            "4. Rückrufnummer und Erreichbarkeit klären." + COMMON_GERMAN_RULES
        ),
        suggested_tools=(
            "create_support_ticket",
            "create_service_request",
            "create_repair_request",
            "run_troubleshooting_flow",
            "request_photo_upload",
            "check_service_status",
            "notify_staff",
            "create_escalation",
        ),
    ),
    UseCaseTemplate.APPOINTMENT_BOOKING: TemplateDefinition(
        key=UseCaseTemplate.APPOINTMENT_BOOKING,
        name_de="Terminvereinbarung",
        name_en="Appointment booking",
        description="Vergibt Termine aus dem freien Kalender.",
        direction=AgentDirection.BOTH,
        default_language="de",
        greeting_de="Guten Tag, Sie erreichen {company}. Möchten Sie einen Termin vereinbaren?",
        greeting_sq="Përshëndetje, {company}. Dëshironi të caktoni një takim?",
        greeting_en="Hello, this is {company}. Would you like to book an appointment?",
        system_prompt_de=(
            "Du vereinbarst Termine für {company}.\n"
            "1. Leistung klären.\n"
            "2. Wunschtermin erfragen — Tag und Tageszeit getrennt.\n"
            "3. Nur Termine anbieten, die tatsächlich frei sind.\n"
            "4. Termin laut wiederholen: Wochentag, Datum, Uhrzeit, Ort.\n"
            "5. Bestätigung anbieten." + COMMON_GERMAN_RULES
        ),
        suggested_tools=(
            "list_available_slots",
            "find_next_available_slot",
            "book_appointment",
            "confirm_appointment",
            "reschedule_appointment",
            "cancel_appointment",
            "send_appointment_confirmation",
            "assign_staff_member",
            "select_location",
        ),
        post_call_summary="appointment",
    ),
    UseCaseTemplate.POST_PURCHASE_FOLLOWUP: TemplateDefinition(
        key=UseCaseTemplate.POST_PURCHASE_FOLLOWUP,
        name_de="Nachkauf-Betreuung",
        name_en="Post-purchase follow-up",
        description="Fragt nach dem Kauf nach der Zufriedenheit.",
        direction=AgentDirection.OUTBOUND,
        default_language="de",
        greeting_de=(
            "Guten Tag, {company}. Sie haben vor kurzem bei uns bestellt. Alles in Ordnung?"
        ),
        greeting_sq="Përshëndetje, {company}. Keni porositur së fundmi. Gjithçka në rregull?",
        greeting_en="Hello, {company}. You ordered recently — is everything okay?",
        system_prompt_de=(
            "Du fragst nach der Zufriedenheit.\n"
            "1. Kurz halten, maximal drei Fragen.\n"
            "2. Bei Problemen sofort Lösung anbieten oder Ticket anlegen.\n"
            "3. Bei Zufriedenheit um eine Bewertung bitten.\n"
            "4. Nie aufdringlich werden." + COMMON_GERMAN_RULES
        ),
        suggested_tools=(
            "find_order",
            "create_support_ticket",
            "record_customer_sentiment",
            "send_survey",
            "record_call_success",
            "create_sales_task",
        ),
    ),
}


def get_template(key: UseCaseTemplate) -> TemplateDefinition:
    return TEMPLATES.get(key, TEMPLATES[UseCaseTemplate.CUSTOM_BLANK])


def list_templates() -> list[TemplateDefinition]:
    return list(TEMPLATES.values())


def render(text: str, variables: dict[str, str]) -> str:
    """Substitute ``{company}`` style placeholders without raising on missing keys."""
    out = text
    for key, value in variables.items():
        out = out.replace("{" + key + "}", value)
    return out
