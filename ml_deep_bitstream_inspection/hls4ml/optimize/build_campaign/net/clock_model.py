"""Fit affine FPGA/host clock bounds from every MMIO read bracket."""


def clock_model(samples, nominal_ns=5.0):
    assert len(samples) == 64
    assert all(sum(row['position'] == position for row in samples) == 32
               for position in ['before', 'after'])
    tick_origin = int(samples[0]['fpga_tick'])
    host_origin = int(samples[0]['host_before_ns'])
    polygon = [(0.9975, -1000), (1.0025, -1000),
               (1.0025, 1000), (0.9975, 1000)]

    def clip(vertices, coefficient_x, coefficient_y, limit):
        result = []
        for first, second in zip(vertices, vertices[1:] + vertices[:1]):
            distance_first = coefficient_x * first[0] + coefficient_y * first[1] - limit
            distance_second = coefficient_x * second[0] + coefficient_y * second[1] - limit
            if distance_first <= 1e-12:
                result.append(first)
            if (distance_first < 0 < distance_second) or (distance_second < 0 < distance_first):
                fraction = distance_first / (distance_first - distance_second)
                result.append((first[0] + fraction * (second[0] - first[0]),
                               first[1] + fraction * (second[1] - first[1])))
        return result

    for row in samples:
        tick_ms = (int(row['fpga_tick']) - tick_origin) * nominal_ns / 1e6
        lower_ms = (int(row['host_before_ns']) - host_origin) / 1e6
        upper_ms = (int(row['host_after_ns']) - host_origin) / 1e6
        assert lower_ms <= upper_ms
        polygon = clip(polygon, tick_ms, 1, upper_ms)
        polygon = clip(polygon, -tick_ms, -1, -lower_ms)
        if not polygon:
            raise ValueError('Inconsistent clock calibration/drift')

    def mapped(tick):
        tick_ms = (int(tick) - tick_origin) * nominal_ns / 1e6
        values = [slope * tick_ms + offset for slope, offset in polygon]
        return host_origin + min(values) * 1e6, host_origin + max(values) * 1e6

    return mapped, dict(ns_per_tick_min=nominal_ns * min(point[0] for point in polygon),
                        ns_per_tick_max=nominal_ns * max(point[0] for point in polygon),
                        model='Affine map satisfying all 64 MMIO brackets')
