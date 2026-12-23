"""Employee payroll salary heads; amounts are stored as integer paise.

Compatibility fields: basic, hra, allowance (all other cash earnings), deduction
(all fixed employee deductions). Employer PF is recorded separately, never paid
as cash to the employee. Generated payroll uses an immutable snapshot.
"""
from decimal import Decimal, ROUND_HALF_UP

MONEY_MAX = Decimal('100000000')
RATE_MAX = Decimal('1000')
SCHEMA = 2
EARNING_FIELDS = ('basic', 'da', 'hra', 'special_allowance', 'ta', 'other_allowance')
DEDUCTION_FIELDS = ('epf_emp', 'income_tax', 'cess', 'esi', 'loan_emi', 'other_deduction')
AMOUNT_INPUTS = ('basic', 'hra_fixed', 'pf_school', 'special_allowance', 'ta',
                 'other_allowance', *DEDUCTION_FIELDS)
RATE_INPUTS = ('da_percent', 'hra_percent')
SNAPSHOT_FIELDS = ('salary_schema', 'basic', 'hra', 'allowance', 'deduction',
                   'da', 'da_percent_bp', 'hra_mode', 'hra_percent_bp',
                   'special_allowance', 'ta', 'other_allowance', 'pf_school',
                   *DEDUCTION_FIELDS, 'gross', 'employer_cost')


def _units(value, maximum, label):
    try:
        n = Decimal(str(value or 0))
        if not n.is_finite() or n < 0 or n > maximum:
            raise ValueError()
        return int((n * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (ValueError, ArithmeticError, TypeError):
        raise ValueError(f'Invalid {label}. Enter a number between 0 and {maximum}.') from None


def _percent(basic_paise, basis_points):
    return (basic_paise * basis_points + 5000) // 10000


def parse_salary(form):
    """Validate user-entered values; never trust client-calculated amounts."""
    vals = {f: _units(form.get(f), MONEY_MAX, f.replace('_', ' '))
            for f in AMOUNT_INPUTS}
    rates = {f: _units(form.get(f), RATE_MAX, f.replace('_', ' '))
             for f in RATE_INPUTS}
    mode = form.get('hra_mode', 'fixed')
    if mode not in ('fixed', 'percent'):
        raise ValueError('Select a valid HRA calculation mode.')
    basic = vals['basic']
    if basic <= 0:
        raise ValueError('Basic salary must be greater than zero.')
    da = _percent(basic, rates['da_percent'])
    hra = (_percent(basic, rates['hra_percent']) if mode == 'percent'
           else vals['hra_fixed'])
    allowance = da + vals['special_allowance'] + vals['ta'] + vals['other_allowance']
    deduction = sum(vals[f] for f in DEDUCTION_FIELDS)
    gross = basic + hra + allowance
    if gross > int(MONEY_MAX * 100) or vals['pf_school'] + gross > int(MONEY_MAX * 100):
        raise ValueError('Gross salary or employer cost exceeds the allowed amount.')
    if deduction > gross:
        raise ValueError('Total employee deductions cannot exceed gross salary.')
    return {
        'salary_schema': SCHEMA, 'basic': basic, 'hra': hra, 'allowance': allowance,
        'deduction': deduction, 'da': da, 'da_percent_bp': rates['da_percent'],
        'hra_mode': mode, 'hra_percent_bp': rates['hra_percent'] if mode == 'percent' else 0,
        'special_allowance': vals['special_allowance'], 'ta': vals['ta'],
        'other_allowance': vals['other_allowance'], 'pf_school': vals['pf_school'],
        **{f: vals[f] for f in DEDUCTION_FIELDS},
        'gross': gross, 'employer_cost': gross + vals['pf_school'],
    }


def salary_snapshot(record):
    """Read legacy or expanded records without changing stored amounts."""
    r = record or {}
    base = {f: r.get(f, 0) or 0 for f in ('basic', 'hra', 'allowance', 'deduction')}
    gross = r.get('gross', sum(base[f] for f in ('basic', 'hra', 'allowance')))
    legacy = r.get('salary_schema') != SCHEMA
    result = {
        **base, 'salary_schema': 1 if legacy else SCHEMA,
        'da': 0, 'da_percent_bp': 0, 'hra_mode': 'fixed', 'hra_percent_bp': 0,
        'special_allowance': 0, 'ta': 0, 'other_allowance': base['allowance'],
        'pf_school': 0, **dict.fromkeys(DEDUCTION_FIELDS, 0),
        'gross': gross,
    }
    result['other_deduction'] = base['deduction']
    if not legacy:
        for f in ('da', 'da_percent_bp', 'hra_mode', 'hra_percent_bp',
                  'special_allowance', 'ta', 'other_allowance', 'pf_school',
                  *DEDUCTION_FIELDS):
            if f in r:
                result[f] = r[f]
    result['employer_cost'] = r.get('employer_cost', gross + result['pf_school'])
    return result


def money_string(paise):
    # Formatting without binary floating point.
    return f'{paise // 100}.{paise % 100:02d}'


def form_values(record):
    snapshot = salary_snapshot(record)
    ans = {f: money_string(snapshot[f]) for f in AMOUNT_INPUTS if f != 'hra_fixed'}
    ans['hra_fixed'] = money_string(snapshot['hra'])
    ans['hra_mode'] = snapshot['hra_mode']
    for f in RATE_INPUTS:
        ans[f] = money_string(snapshot[f + '_bp'])
    return ans


def monthly_net(snapshot, attendance_deduction):
    # Retain the existing no-negative-pay policy and attendance computation.
    return max(0, snapshot['gross'] - snapshot['deduction'] - attendance_deduction)
