"""Validarea comună CP4: toate controalele științifice, fără exporturi intermediare."""

def validate(root, full_replay=False):
    from cp4_stage2.validation import validate as unified_validate
    return unified_validate(root, full_replay)
