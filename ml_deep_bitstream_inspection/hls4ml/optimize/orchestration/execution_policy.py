"""Execution policy is separate from scientific admission and device ownership."""

POLICIES = ('iterative', 'strict')


def policy(value):
    if value not in POLICIES:
        raise ValueError('execution_policy must be iterative or strict')
    return value


def smoke_inputs(inputs):
    """Smallest, largest and both sides of the preprocessing boundary."""
    ordered = sorted(inputs, key=lambda item: (item['bytes'], item['id']))
    selected = [ordered[0], ordered[-1]]
    below = [item for item in ordered if item['bytes'] < 4 * 1024 * 1024]
    above = [item for item in ordered if item['bytes'] >= 4 * 1024 * 1024]
    if below:
        selected.append(below[-1])
    if above:
        selected.append(above[0])
    return list({item['id']: item for item in selected}.values())
