"""Order identifiers embedded in human-entered financial notes."""
import re


def contains_order_reference(note: str | None, order_no: str) -> bool:
    """Chinese prose and punctuation delimit a reference; ASCII identifier characters do not."""
    order_no = order_no.strip()
    return len(order_no) >= 4 and re.search(
        rf"(?<![A-Za-z0-9_-]){re.escape(order_no)}(?![A-Za-z0-9_-])", note or ""
    ) is not None
