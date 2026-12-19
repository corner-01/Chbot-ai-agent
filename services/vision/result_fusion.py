"""Deterministic fusion of exact OCR facts and semantic VLM evidence."""

from __future__ import annotations

import unicodedata
from typing import Iterable, Optional

from rag.identifiers import extract_fault_codes, extract_models
from services.vision.brands import allowed_brands, matches_brand
from services.vision.ocr_engine import extract_measurements
from services.vision.schemas import (
    FusedConnection,
    MultimodalFusionResult,
    OCRExtraction,
    VisionInferenceResult,
    VisualConnection,
)

_FAULT_TERMS = (
    "fault",
    "error",
    "alarm",
    "warning",
    "failure",
    "故障",
    "错误",
    "告警",
    "报警",
    "异常",
)


def _lookup_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


def _is_present(ocr_lookup: str, value: Optional[str]) -> bool:
    if not value:
        return False
    candidate = _lookup_text(value)
    return bool(candidate) and candidate in ocr_lookup


def _deduplicate_strings(values: Iterable[str]) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for raw_value in values:
        value = raw_value.strip()
        key = _lookup_text(value)
        if not value or not key or key in seen:
            continue
        seen.add(key)
        result.append(value)
    return tuple(result)


def _fault_has_ocr_support(fault: str, ocr_text: str) -> bool:
    codes = extract_fault_codes(fault)
    if codes:
        return codes.issubset(extract_fault_codes(ocr_text))
    ocr_casefold = ocr_text.casefold()
    return any(term in fault.casefold() and term in ocr_casefold for term in _FAULT_TERMS)


def _fuse_connections(
    connections: Iterable[VisualConnection],
    ocr_lookup: str,
) -> tuple[FusedConnection, ...]:
    fused: list[FusedConnection] = []
    seen: set[tuple[str, str, str]] = set()
    for connection in connections:
        label = connection.label.strip() if connection.label else None
        key = (
            _lookup_text(connection.source),
            _lookup_text(connection.target),
            _lookup_text(label or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        terms_present = (
            _is_present(ocr_lookup, connection.source)
            and _is_present(ocr_lookup, connection.target)
            and (label is None or _is_present(ocr_lookup, label))
        )
        fused.append(
            FusedConnection(
                source=connection.source,
                target=connection.target,
                label=label,
                ocr_terms_present=terms_present,
            )
        )
    return tuple(fused)


def _build_evidence_summary(
    *,
    image_type: str,
    manufacturer: Optional[str],
    product_model: Optional[str],
    visible_status: tuple[str, ...],
    measurements: tuple,
    possible_faults: tuple[str, ...],
    connections: tuple[FusedConnection, ...],
) -> str:
    parts = [f"image_type={image_type}"]
    if manufacturer:
        parts.append(f"manufacturer={manufacturer}")
    if product_model:
        parts.append(f"product_model={product_model}")
    if visible_status:
        parts.append("visible_status=" + "; ".join(visible_status))
    if measurements:
        parts.append("ocr_measurements=" + ", ".join(item.normalized for item in measurements))
    if possible_faults:
        parts.append("explicit_faults=" + "; ".join(possible_faults))
    supported_connections = [item for item in connections if item.ocr_terms_present]
    if supported_connections:
        component_names: list[str] = []
        for item in supported_connections[:8]:
            component_names.extend([item.source, item.target])
            if item.label:
                component_names.append(item.label)
        parts.append(
            "ocr_supported_component_terms=" + ", ".join(_deduplicate_strings(component_names))
        )
    return " | ".join(parts)


def fuse_multimodal_results(
    ocr: OCRExtraction,
    vision: VisionInferenceResult,
    *,
    user_question: Optional[str] = None,
) -> MultimodalFusionResult:
    """Fuse two independent evidence sources without allowing VLM fact repair."""

    ocr_text = ocr.full_text
    ocr_lookup = _lookup_text(ocr_text)
    visual = vision.extraction
    conflicts: list[str] = []
    warnings = list(vision.normalization_warnings)

    brands = allowed_brands()
    observed = [brand for brand in brands if matches_brand(brand, ocr_text)]
    out_of_domain = visual.out_of_domain or (bool(brands) and not observed)
    manufacturer = (visual.manufacturer or "").strip() or None
    if len(observed) > 1:
        conflicts.append("Multiple configured manufacturers appear in this image.")
    if observed:
        if manufacturer and not matches_brand(observed[0], manufacturer):
            conflicts.append("The visual manufacturer conflicts with the OCR brand.")
        manufacturer = observed[0]
    elif manufacturer and not _is_present(ocr_lookup, manufacturer):
        conflicts.append("The visual manufacturer has no matching OCR evidence.")
        manufacturer = None

    visual_model = visual.product_model.strip() if visual.product_model else None
    ocr_models = set(extract_models(ocr_text))
    visual_models = set(extract_models(visual_model or ""))
    if visual_model and (
        visual_models.issubset(ocr_models)
        if visual_models
        else _is_present(ocr_lookup, visual_model)
    ):
        product_model = visual_model
    else:
        product_model = None
        if visual_model:
            conflicts.append(f"VLM product model is not supported by OCR: {visual_model}")

    ocr_codes = extract_fault_codes(ocr_text)
    question = (user_question or "").strip()
    if len(ocr_models) > 1 or len(ocr_codes) > 1:
        conflicts.append("Multiple device identifiers require manual confirmation.")
    if not visual_model and len(ocr_models) == 1:
        product_model = next(iter(ocr_models))
    if set(extract_models(question)) - ocr_models or extract_fault_codes(question) - ocr_codes:
        conflicts.append("The question contains a device identifier not confirmed by OCR.")
    if not ocr_text.strip():
        conflicts.append("No legible text was found.")

    measured = {m.normalized for m in (*ocr.measurements, *extract_measurements(ocr_text))}

    def corroborated(text: str) -> bool:
        return (
            ocr_models.issuperset(extract_models(text))
            and ocr_codes.issuperset(extract_fault_codes(text))
            and all(m.normalized in measured for m in extract_measurements(text))
        )

    supported_faults: list[str] = []
    for fault in visual.possible_faults:
        if _fault_has_ocr_support(fault, ocr_text) and corroborated(fault):
            supported_faults.append(fault)
        else:
            conflicts.append(f"VLM fault has no OCR evidence and was removed: {fault}")

    connections = _fuse_connections(visual.connections, ocr_lookup)
    unsupported_connection_count = sum(
        1 for connection in connections if not connection.ocr_terms_present
    )
    if unsupported_connection_count:
        warnings.append(
            f"{unsupported_connection_count} VLM connection(s) lack complete OCR term "
            "support and remain unverified."
        )
    if ocr.discarded_blocks:
        warnings.append(f"OCR discarded {ocr.discarded_blocks} low-confidence text block(s).")

    supported_status = []
    for status in visual.visible_status:
        if corroborated(status):
            supported_status.append(status)
        else:
            conflicts.append("Visual status has an unsupported identifier or measurement.")
    visible_status = _deduplicate_strings(supported_status)
    observations = _deduplicate_strings(visual.observations)
    if len(ocr_codes) == 1 and not any(extract_fault_codes(f) for f in supported_faults):
        supported_faults.append(next(iter(ocr_codes)))
    possible_faults = _deduplicate_strings(supported_faults)
    measurements = tuple(ocr.measurements)
    evidence_summary = _build_evidence_summary(
        image_type=visual.image_type,
        manufacturer=manufacturer,
        product_model=product_model,
        visible_status=visible_status,
        measurements=measurements,
        possible_faults=possible_faults,
        connections=connections,
    )
    if len(evidence_summary) > 2000:
        conflicts.append("Too much evidence for a single request. Crop to one display.")
    if out_of_domain:
        retrieval_query = ""
    else:
        # Preserve the evidence and its origin marker even when the prompt is long.
        question_budget = max(0, 2000 - len(evidence_summary) - len("question= | "))
        retrieval_query = (
            f"question={question[:question_budget]} | {evidence_summary}"
            if question and question_budget
            else evidence_summary[:2000]
        )

    return MultimodalFusionResult(
        image_type=visual.image_type,
        manufacturer=manufacturer,
        product_model=product_model,
        visible_status=visible_status,
        measurements=measurements,
        connections=connections,
        observations=observations,
        possible_faults=possible_faults,
        out_of_domain=out_of_domain,
        retrieval_allowed=not out_of_domain and not conflicts,
        evidence_summary=evidence_summary,
        retrieval_query=retrieval_query,
        conflicts=_deduplicate_strings(conflicts),
        warnings=_deduplicate_strings(warnings),
    )
