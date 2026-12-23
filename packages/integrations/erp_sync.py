from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Dict, Optional

from packages.domain_clinic.models import Appointment

HttpReqFn = Callable[[str, str, Dict[str, str], Optional[Dict[str, Any]], float], Awaitable[Dict[str, Any]]]


async def _default_http_request(
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]],
    timeout: float,
) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.request(method, url, headers=headers, json=payload)
        resp.raise_for_status()
        if not resp.content:
            return {"ok": True}
        return resp.json()


class ClinicERPAdapter(ABC):
    """
    Pluggable bidirectional sync adapter for Brazilian aesthetic clinic ERPs:
    - Google Calendar (`google_calendar`)
    - Belle Software (`belle`)
    - Clínica nas Nuvens (`clinica_nas_nuvens`)
    - Feegow Clinic (`feegow`)
    """

    @abstractmethod
    async def push_appointment(
        self,
        appointment: Appointment,
        patient_name: str = "Paciente",
        procedure_name: str = "",
        professional_name: str = "",
    ) -> str:
        """Creates or updates appointment in external ERP and returns `external_erp_id`."""

    @abstractmethod
    async def cancel_appointment(self, external_erp_id: str, reason: str) -> None:
        """Marks appointment cancelled in external ERP."""


class NoopERPAdapter(ClinicERPAdapter):
    """Default local adapter when no external ERP is configured."""

    async def push_appointment(
        self,
        appointment: Appointment,
        patient_name: str = "Paciente",
        procedure_name: str = "",
        professional_name: str = "",
    ) -> str:
        return f"local_erp_{appointment.id}"

    async def cancel_appointment(self, external_erp_id: str, reason: str) -> None:
        return None


class GoogleCalendarERPAdapter(ClinicERPAdapter):
    """Google Calendar REST v3 adapter (supports OAuth Bearer token & Brazil timezone)."""

    def __init__(
        self,
        calendar_id: str = "primary",
        access_token: str = "",
        timezone: str = "America/Sao_Paulo",
        http_request: Optional[HttpReqFn] = None,
    ) -> None:
        self.calendar_id = calendar_id
        self.access_token = access_token
        self.timezone = timezone
        self._http = http_request or _default_http_request

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    async def push_appointment(
        self,
        appointment: Appointment,
        patient_name: str = "Paciente",
        procedure_name: str = "",
        professional_name: str = "",
    ) -> str:
        url = f"https://www.googleapis.com/calendar/v3/calendars/{self.calendar_id}/events"
        title = f"{procedure_name or appointment.procedure_slug} — {patient_name}"
        desc = (
            f"Chegada (anestésico): {appointment.patient_arrival_at.strftime('%H:%M')}\n"
            f"Profissional: {professional_name or appointment.professional_id}\n"
            f"Sala: {appointment.room_id} | Aparelho: {appointment.device_id or 'N/A'}\n"
            f"Status: {appointment.status.value} | ID Interno: {appointment.id}"
        )
        payload = {
            "summary": title,
            "description": desc,
            "start": {"dateTime": appointment.exec_starts_at.isoformat(), "timeZone": self.timezone},
            "end": {"dateTime": appointment.exec_ends_at.isoformat(), "timeZone": self.timezone},
            "extendedProperties": {
                "private": {
                    "clinic_appointment_id": appointment.id,
                    "room_id": appointment.room_id,
                    "device_id": appointment.device_id or "",
                }
            },
        }
        data = await self._http("POST", url, self._headers(), payload, 10.0)
        return str(data["id"])

    async def cancel_appointment(self, external_erp_id: str, reason: str) -> None:
        url = f"https://www.googleapis.com/calendar/v3/calendars/{self.calendar_id}/events/{external_erp_id}"
        await self._http("DELETE", url, self._headers(), None, 10.0)


class BelleSoftwareERPAdapter(ClinicERPAdapter):
    """Belle Software REST API adapter (popular aesthetic clinic ERP in Brazil)."""

    def __init__(
        self,
        base_url: str,
        api_token: str,
        clinic_unit_id: str = "1",
        http_request: Optional[HttpReqFn] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token
        self.clinic_unit_id = clinic_unit_id
        self._http = http_request or _default_http_request

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json",
        }

    async def push_appointment(
        self,
        appointment: Appointment,
        patient_name: str = "Paciente",
        procedure_name: str = "",
        professional_name: str = "",
    ) -> str:
        payload = {
            "codEstabelecimento": self.clinic_unit_id,
            "data": appointment.exec_starts_at.strftime("%d/%m/%Y"),
            "horaInicio": appointment.exec_starts_at.strftime("%H:%M"),
            "horaFim": appointment.exec_ends_at.strftime("%H:%M"),
            "horaChegadaAnestesico": appointment.patient_arrival_at.strftime("%H:%M"),
            "profissionalId": appointment.professional_id,
            "salaId": appointment.room_id,
            "aparelhoId": appointment.device_id,
            "procedimento": procedure_name or appointment.procedure_slug,
            "clienteNome": patient_name,
            "referenciaExterna": appointment.id,
        }
        data = await self._http("POST", f"{self.base_url}/agendamento/incluir", self._headers(), payload, 10.0)
        return str(data.get("codAgendamento") or data.get("id"))

    async def cancel_appointment(self, external_erp_id: str, reason: str) -> None:
        payload = {"codAgendamento": external_erp_id, "motivoCancelamento": reason}
        await self._http("POST", f"{self.base_url}/agendamento/cancelar", self._headers(), payload, 10.0)


class ClinicaNasNuvensERPAdapter(ClinicERPAdapter):
    """Clínica nas Nuvens REST API adapter."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        clinic_id: str = "",
        http_request: Optional[HttpReqFn] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.clinic_id = clinic_id
        self._http = http_request or _default_http_request

    def _headers(self) -> Dict[str, str]:
        return {
            "X-API-KEY": self.api_key,
            "Content-Type": "application/json",
        }

    async def push_appointment(
        self,
        appointment: Appointment,
        patient_name: str = "Paciente",
        procedure_name: str = "",
        professional_name: str = "",
    ) -> str:
        payload = {
            "clinica_id": self.clinic_id,
            "profissional_id": appointment.professional_id,
            "sala_id": appointment.room_id,
            "equipamento_id": appointment.device_id,
            "inicio": appointment.exec_starts_at.isoformat(),
            "fim": appointment.exec_ends_at.isoformat(),
            "paciente_nome": patient_name,
            "procedimento_slug": appointment.procedure_slug,
            "external_id": appointment.id,
        }
        data = await self._http("POST", f"{self.base_url}/v1/agendamentos", self._headers(), payload, 10.0)
        return str(data["id"])

    async def cancel_appointment(self, external_erp_id: str, reason: str) -> None:
        payload = {"status": "CANCELADO", "motivo": reason}
        await self._http(
            "PATCH",
            f"{self.base_url}/v1/agendamentos/{external_erp_id}/cancelar",
            self._headers(),
            payload,
            10.0,
        )


class FeegowERPAdapter(ClinicERPAdapter):
    """Feegow Clinic REST API adapter (`x-access-token`)."""

    def __init__(
        self,
        access_token: str,
        base_url: str = "https://api.feegow.com/v1/api",
        http_request: Optional[HttpReqFn] = None,
    ) -> None:
        self.access_token = access_token
        self.base_url = base_url.rstrip("/")
        self._http = http_request or _default_http_request

    def _headers(self) -> Dict[str, str]:
        return {
            "x-access-token": self.access_token,
            "Content-Type": "application/json",
        }

    async def push_appointment(
        self,
        appointment: Appointment,
        patient_name: str = "Paciente",
        procedure_name: str = "",
        professional_name: str = "",
    ) -> str:
        payload = {
            "profissional_id": appointment.professional_id,
            "procedimento_id": appointment.procedure_slug,
            "paciente_id": appointment.patient_id,
            "data": appointment.exec_starts_at.strftime("%d-%m-%Y"),
            "horario": appointment.exec_starts_at.strftime("%H:%M:%S"),
            "notas": f"{procedure_name or appointment.procedure_slug} | Chegada anestésico {appointment.patient_arrival_at.strftime('%H:%M')} | Sala {appointment.room_id}",
        }
        data = await self._http("POST", f"{self.base_url}/appoints/new-appoint", self._headers(), payload, 10.0)
        content = data.get("content", data)
        return str(content.get("agendamento_id") or content.get("id"))

    async def cancel_appointment(self, external_erp_id: str, reason: str) -> None:
        payload = {"agendamento_id": external_erp_id, "obs": reason}
        await self._http("POST", f"{self.base_url}/appoints/cancel-appoint", self._headers(), payload, 10.0)


def create_erp_adapter(
    provider: Optional[str] = None,
    http_request: Optional[HttpReqFn] = None,
) -> ClinicERPAdapter:
    """Factory reading ERP_PROVIDER from environment (`google_calendar`, `belle`, `clinica_nas_nuvens`, `feegow`)."""
    selected = (provider or os.getenv("ERP_PROVIDER", "noop")).strip().lower()

    if selected == "google_calendar":
        return GoogleCalendarERPAdapter(
            calendar_id=os.getenv("GOOGLE_CALENDAR_ID", "primary"),
            access_token=os.getenv("GOOGLE_CALENDAR_ACCESS_TOKEN", ""),
            http_request=http_request,
        )
    if selected == "belle":
        return BelleSoftwareERPAdapter(
            base_url=os.getenv("BELLE_API_BASE_URL", "https://app.bellesoftware.com.br/api/release/controller/IntegracaoExterna"),
            api_token=os.getenv("BELLE_API_TOKEN", ""),
            clinic_unit_id=os.getenv("BELLE_UNIT_ID", "1"),
            http_request=http_request,
        )
    if selected == "clinica_nas_nuvens":
        return ClinicaNasNuvensERPAdapter(
            base_url=os.getenv("CNN_API_BASE_URL", "https://api.clinicanasnuvens.com.br"),
            api_key=os.getenv("CNN_API_KEY", ""),
            clinic_id=os.getenv("CNN_CLINIC_ID", ""),
            http_request=http_request,
        )
    if selected == "feegow":
        return FeegowERPAdapter(
            access_token=os.getenv("FEEGOW_ACCESS_TOKEN", ""),
            base_url=os.getenv("FEEGOW_API_BASE_URL", "https://api.feegow.com/v1/api"),
            http_request=http_request,
        )
    return NoopERPAdapter()
