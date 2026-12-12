"""High-precision cross-family link shares for the tracing master sheet.

Float64 silently underflows the Gaussian weight of a far cross-family edge to
zero (``exp(-0.5 * (d / sigma) ** 2)`` drops below 5e-324 quickly), which is why
every sample in a clean two-family board reports a within-family share of 1.
The tracing sheet needs the *cross-family* share, so the same symmetric k-NN
graph is re-weighed in decimal arithmetic that keeps hundreds of orders of
magnitude, without changing the graph layout used by the clustering.
"""

from decimal import Decimal, ROUND_FLOOR, localcontext

from .graph import layout

SPAN = Decimal(10000)
SIGNIFICANT = 12
PRECISION = 90
# Keep exponents far beyond float64's range so a genuinely tiny cross-weight
# (exp(-d²/2σ²) with d/σ in the hundreds) never collapses to a hard zero.
EXPONENT_FLOOR = -999_999_999_999
EXPONENT_CEILING = 999_999_999_999

INSIDE = "纸内"
BELOW = "低于下限"
ABOVE = "高于上限"

TRACING_KEYS = ["sample_id", "跨族占比", "量程下限", "量程上限", "落点"]


def _set_context(context):
    context.prec = PRECISION
    context.Emin = EXPONENT_FLOOR
    context.Emax = EXPONENT_CEILING


def _decimal_points(features):
    return [[Decimal(repr(float(value))) for value in row] for row in features]


def _edge_distances(features, edges):
    """Exact Euclidean distances for the graph edges only."""
    points = _decimal_points(features)
    count = len(points)
    distances = {}
    for left in range(count):
        for right in range(left + 1, count):
            if not edges[left, right]:
                continue
            squared = sum((a - b) ** 2 for a, b in zip(points[left], points[right]))
            distance = squared.sqrt()
            distances[(left, right)] = distance
            distances[(right, left)] = distance
    return distances


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def _weight(distance, bandwidth):
    if distance == 0:
        return Decimal(1)
    ratio = distance / bandwidth
    return (-(ratio * ratio) / 2).exp()


def cross_family_shares(features, labels):
    """Return ``{index: cross-family share}`` measured on the k-NN graph.

    The share is the weight of edges to samples in another family divided by the
    weight of every incident edge, both taken from the same symmetric neighbour
    graph the clustering was built on.
    """
    count = len(labels)
    _, edges, _ = layout(features)
    with localcontext() as context:
        _set_context(context)
        distances = _edge_distances(features, edges)
        positive = [distance for distance in distances.values() if distance > 0]
        if not positive:
            raise ValueError("近邻图无可用的正距离。请补录响应不同的拼样。")
        bandwidth = Decimal("0.7") * _median(positive)
        shares = []
        for source in range(count):
            total = Decimal(0)
            crossed = Decimal(0)
            for neighbour in range(count):
                key = (source, neighbour)
                if source == neighbour or key not in distances:
                    continue
                weight = _weight(distances[key], bandwidth)
                total += weight
                if labels[source] != labels[neighbour]:
                    crossed += weight
            shares.append(crossed / total if total else Decimal(0))
        return shares


def _significant(value, digits, rounding):
    """Quantise to ``digits`` significant figures with a directed rounding."""
    if value == 0:
        return Decimal(0)
    quantum = Decimal(1).scaleb(value.adjusted() - digits + 1)
    return value.quantize(quantum, rounding=rounding)


def _scientific(value):
    if value == 0:
        return "0"
    return format(value.normalize(), "E")


def _floor(value, digits=SIGNIFICANT):
    return _significant(value, digits, ROUND_FLOOR)


def _range_for(shares):
    """One shared scale that keeps as many selected shares on the sheet as possible.

    The lower bound is anchored on the smallest positive share, so the original
    pattern always keeps a point on the sheet.  The span is at most 10000x; a
    companion share more than four decades above the anchor cannot fit and is
    reported as above the upper bound instead.
    """
    positive = [share for share in shares if share > 0]
    if not positive:
        return Decimal(0), Decimal(0)
    anchor = min(positive)
    largest = max(shares)
    lower = _floor(anchor)
    upper = lower * SPAN
    if largest > upper and largest <= anchor * SPAN:
        # The paper still covers both; hug the anchor exactly rather than lose
        # the upper share to the rounding of the low end.
        lower = anchor
        upper = anchor * SPAN
    return lower, upper


def _location(share, lower, upper):
    if share < lower:
        return BELOW
    if share > upper:
        return ABOVE
    return INSIDE


def tracing_draft(rows, result_rows, selected_ids):
    """Build the tracing rows for the samples ticked by the tracer.

    ``rows`` are the imported swatch rows, ``result_rows`` the run's family
    assignment rows and ``selected_ids`` the samples ticked on the family sheet.
    """
    from .swatches import order_swatches

    swatches, features = order_swatches(rows)
    index = {swatch["sample_id"]: position for position, swatch in enumerate(swatches)}
    labels = [None] * len(swatches)
    for row in result_rows:
        position = index.get(row["sample_id"])
        if position is not None:
            labels[position] = row["family"]
    if any(label is None for label in labels):
        raise ValueError("计算结果的样片与导入数据不一致，无法复核跨族占比。")

    chosen = list(dict.fromkeys(selected_ids))
    missing = [sample for sample in chosen if sample not in index]
    if missing:
        raise ValueError(f"标样 {', '.join(missing)} 不在本次分族单中。")
    if not chosen:
        raise ValueError("描图至少需要一块标样。")
    if len(chosen) > 2:
        raise ValueError("一张描图底稿最多容纳两块标样。")

    with localcontext() as context:
        _set_context(context)
        shares = cross_family_shares(features, labels)
        selected = [shares[index[sample]] for sample in chosen]
        lower, upper = _range_for(selected)
        lower_text, upper_text = _scientific(lower), _scientific(upper)
        sheet = []
        for sample, share in zip(chosen, selected):
            sheet.append({
                "sample_id": sample,
                "跨族占比": _scientific(_floor(share)),
                "量程下限": lower_text,
                "量程上限": upper_text,
                "落点": _location(share, lower, upper),
            })
        return sheet
