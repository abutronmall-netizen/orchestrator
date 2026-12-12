def calculate_stop_loss(atr, regime, trade_type):
    multiplier = 1.0

    if trade_type == "scalp":
        multiplier = 0.8
    elif trade_type == "swing":
        multiplier = 1.5
    elif trade_type == "earnings":
        multiplier = 2.5

    if regime == "choppy":
        multiplier *= 1.3
    elif regime == "trend":
        multiplier *= 0.9

    return round(atr * multiplier, 2)
