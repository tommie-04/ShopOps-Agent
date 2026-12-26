from store import GeminiSpend, day, require, transaction

DAILY_LIMIT = 5_000_000_000  # USD 5 in nanodollars
OUTPUT_LIMIT = 1024
INPUT_RATE = 300
OUTPUT_RATE = 2500
# Reserve the provider's full input ceiling since the SDK context window is advisory.
HOLD = 1_048_576 * INPUT_RATE + OUTPUT_LIMIT * OUTPUT_RATE


def reserve(model):
    require(model == "gemini-3.5-flash-lite", "该模型未配置计费规则")
    with transaction(True) as s:
        date = day()
        row = s.get(GeminiSpend, date)
        if row is None:
            row = GeminiSpend(date=date, nanodollars=0)
            s.add(row)
        require(row.nanodollars + HOLD <= DAILY_LIMIT, "今日 Gemini 预算不足，请稍后再试")
        row.nanodollars += HOLD
    return date


def settle(date, inputs, total, outputs):
    if inputs <= 0 or total <= inputs:
        return
    cost = inputs * INPUT_RATE + max(outputs, total - inputs) * OUTPUT_RATE
    with transaction(True) as s:
        s.get(GeminiSpend, date).nanodollars += cost - HOLD
