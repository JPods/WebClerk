"""Lines left at security_level 0 by a writer that skips the line's save (a bulk load) or by the
save as it was before 2026-12-20. The rule itself is models/document_level."""
from typing import Dict, List, Tuple


def document_field(line_model) -> str:
    """The line's foreign key to its document: the model is named for it (orderline → order)."""
    return line_model._meta.model_name.removesuffix('line')


def lines_at_zero(lines) -> List[Tuple[int, int, int]]:
    """(document id, line id, document level) for each line of the queryset at 0."""
    doc = document_field(lines.model)
    return list(lines.filter(security_level=0).order_by(f'{doc}_id', 'pk')
                .values_list(f'{doc}_id', 'pk', f'{doc}__security_level'))


def give_document_level(lines) -> int:
    """Give each line at 0 its document's level. A queryset update: nothing else on the line moves."""
    by_level: Dict[int, List[int]] = {}
    for _doc_id, pk, level in lines_at_zero(lines):
        if level:
            by_level.setdefault(level, []).append(pk)
    return sum(lines.model.objects.filter(pk__in=pks).update(security_level=level)
               for level, pks in by_level.items())
