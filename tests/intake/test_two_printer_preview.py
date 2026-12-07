from print_handy.intake.two_printer_preview import prepare_two_printer_offer, two_printer_preview
from tests.test_split_assignment import NOW, PLATES, PRINTERS, evidence


def test_offer_requires_a_known_one_plate_refusal_and_verified_assignment():
    inputs = (PLATES, PRINTERS, *evidence())
    names = {'printer-a': 'Printer A', 'printer-b': 'Printer B'}
    for fits in (True, None):
        assert prepare_two_printer_offer(*inputs, now=NOW, fits_on_one_plate=fits,
                                         printer_names=names) is None
    missing = prepare_two_printer_offer(PLATES, PRINTERS, inputs[2], inputs[3], inputs[4], (),
                                        now=NOW, fits_on_one_plate=False, printer_names=names)
    assert missing is None
    offer = prepare_two_printer_offer(*inputs, now=NOW, fits_on_one_plate=False, printer_names=names)
    assert offer is not None
    assignment, text = offer
    assert assignment == {'plate-a': 'printer-a', 'plate-b': 'printer-b'}
    assert 'Printer A: Plate plate-a\nPrinter B: Plate plate-b' in text
    assert text.endswith('Each printer needs its own bed-clear and start confirmation.')


def test_preview_groups_each_plate_under_its_exact_destination():
    assert two_printer_preview({'1': 'a', '2': 'b', '3': 'a'}, ['1', '2', '3'],
                               {'a': 'Printer A', 'b': 'Printer B'}) == (
        'Split across two printers?\n'
        'Printer A: Plates 1, 3\n'
        'Printer B: Plate 2\n'
        'Each printer needs its own bed-clear and start confirmation.'
    )


def test_preview_refuses_missing_or_ambiguous_assignment():
    names = {'a': 'Printer A', 'b': 'Printer B'}
    assert two_printer_preview({'1': 'a'}, ['1', '2'], names) is None
    assert two_printer_preview({'1': 'a', '2': 'a'}, ['1', '2'], names) is None
    assert two_printer_preview({'1': 'a', '2': 'b'}, ['1', '2', '2'], names) is None
    assert two_printer_preview({'1': 'a', '2': 'b'}, ['1', '2'], {'a': 'Printer A'}) is None
    assert two_printer_preview({'1': 'a', '2': 'b'}, ['1', '2'],
                               {'a': 'Printer A', 'b': 'printer a'}) is None


def test_preview_escapes_formatting_and_refuses_overlong_or_multiline_labels():
    assignment = {'1': 'a', '2': 'b'}
    preview = two_printer_preview(assignment, ['1', '2'], {'a': '*Printer A*', 'b': 'Printer B'})
    assert preview is not None and r'\*Printer A\*: Plate 1' in preview
    assert two_printer_preview(assignment, ['1', '2'], {'a': 'x' * 1801, 'b': 'B'}) is None
    assert two_printer_preview(assignment, ['1', '2'], {'a': 'Printer\nB', 'b': 'B'}) is None
