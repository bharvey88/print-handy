"""Chat copy for a split assignment. Rendering never approves or starts a job."""
from collections.abc import Mapping, Sequence

from ..split_assignment import plan_two_printer_assignment


def prepare_two_printer_offer(plates, printers, fit_proofs, compatibility_proofs,
                              commissioning_proofs, readiness_proofs, *, now,
                              fits_on_one_plate, printer_names):
    """Return the exact proposed assignment and its copy, not an approval.

    Callers must supply an explicit negative from the normal one-plate check.
    An unknown verdict cannot justify offering a two-printer split.
    """
    if fits_on_one_plate is not False:
        return None
    plates = tuple(plates)
    assignment = plan_two_printer_assignment(
        plates, printers, fit_proofs, compatibility_proofs, commissioning_proofs,
        readiness_proofs, now=now,
    )
    if assignment is None:
        return None
    text = two_printer_preview(assignment, [plate.plate_id for plate in plates], printer_names)
    return (assignment, text) if text is not None else None


def two_printer_preview(assignment: Mapping[str, str], plate_order: Sequence[str],
                        printer_names: Mapping[str, str]) -> str | None:
    """Show each plate exactly once, grouped under its named destination."""
    if len(plate_order) < 2 or len(set(plate_order)) != len(plate_order) or set(assignment) != set(plate_order):
        return None
    groups: dict[str, list[str]] = {}
    for plate in plate_order:
        groups.setdefault(assignment[plate], []).append(plate)
    if len(groups) != 2:
        return None
    names = [(printer_names.get(printer_id) or '').strip() for printer_id in groups]
    if (any(not name or not name.isprintable() for name in names)
            or len({name.casefold() for name in names}) != 2
            or any(not plate.strip() or not plate.isprintable() for plate in plate_order)):
        return None

    def literal(text):
        return ''.join('\\' + char if char in r'\`*_~[]<>|' else char for char in text)

    lines = ['Split across two printers?']
    for name, plates in zip(names, groups.values(), strict=True):
        noun = 'Plate' if len(plates) == 1 else 'Plates'
        lines.append(f'{literal(name)}: {noun} {", ".join(map(literal, plates))}')
    lines.append('Each printer needs its own bed-clear and start confirmation.')
    text = '\n'.join(lines)
    return text if len(text) <= 1800 else None
