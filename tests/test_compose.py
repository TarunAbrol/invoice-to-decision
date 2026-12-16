"""Send to vendor: the mailto link that opens a drafted vendor email in the person's own mail app."""
from engine import compose

DRAFT = "Subject: Correction needed on LIT-2026-0278\n\nHello Litware team,\n\nPlease fix it.\n\nThanks,\nAP"


def test_a_draft_splits_into_its_subject_and_message():
    assert compose.split_draft(DRAFT) == ("Correction needed on LIT-2026-0278",
                                          "Hello Litware team,\n\nPlease fix it.\n\nThanks,\nAP")


def test_a_draft_without_a_subject_line_is_all_message():
    assert compose.split_draft("Hello,\nPlease fix it.") == ("", "Hello,\nPlease fix it.")


def test_the_link_encodes_spaces_line_breaks_and_symbols():
    # mail apps want %20 for spaces and %0D%0A for line breaks; # and & would cut the subject short
    assert compose.mailto("billing@litware.example", "Invoice #12 & PO", "Hi,\nline 2") == (
        "mailto:billing@litware.example?subject=Invoice%20%2312%20%26%20PO&body=Hi%2C%0D%0Aline%202")


def test_without_an_address_the_link_still_fills_the_subject_and_message():
    assert compose.mailto("", "Hi", "Text") == "mailto:?subject=Hi&body=Text"


def test_the_address_is_the_sender_of_the_email_the_invoice_came_in():
    result = {"email": {"sender": "Litware Billing <Billing@Litware.example>"}}
    assert compose.vendor_address(result) == "billing@litware.example"


def test_an_upload_or_a_sample_has_no_address():
    assert compose.vendor_address({"decision": "REJECT"}) == ""
    assert compose.vendor_address({"email": {"sender": None}}) == ""


def test_a_sender_at_our_own_company_is_not_the_vendor():
    # a colleague who forwarded the invoice by hand shows as its sender: don't write to them by mistake
    result = {"email": {"sender": "Asha <asha@company.example>"}}
    assert compose.vendor_address(result, own_email="ap@Company.example") == ""
    assert compose.vendor_address(result, own_email="ap@other.example") == "asha@company.example"


def test_a_sender_that_isnt_a_plain_address_is_not_used():
    # "?" or "&" in an address would add fields to the link, such as a hidden copy to someone else
    for sender in ("unknown sender", "<a@b.example?bcc=c@d.example>", "x@y"):
        assert compose.vendor_address({"email": {"sender": sender}}) == ""


def test_send_link_for_a_result_puts_it_all_together():
    result = {"email": {"sender": "billing@litware.example"}}
    assert compose.send_link(result, "Subject: Hi\n\nText") == "mailto:billing@litware.example?subject=Hi&body=Text"
