def calculate_position_size(
    account_size,
    risk_pct,
    stop_loss_distance,
    price
):
    risk_dollars = account_size * (risk_pct / 100)

    if stop_loss_distance <= 0:
        return 0

    size = risk_dollars / stop_loss_distance
    return int(size)
