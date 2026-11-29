"use strict";
// Pure arithmetic / JSON boundary probe. No application or database changes.
const cap = 999_999_999_999n;
const safe = BigInt(Number.MAX_SAFE_INTEGER);
// 9,007 maximum amounts plus one amount just one dong below the maximum.
const exactTotal = 9_008n * cap - 1n;
const parsedAsNumber = JSON.parse('{"total_vnd":' + exactTotal.toString() + '}').total_vnd;
const parsedAsString = JSON.parse(JSON.stringify({ total_vnd: exactTotal.toString() })).total_vnd;
const exactAfterStringTransport = BigInt(parsedAsString);
if (exactAfterStringTransport !== exactTotal) throw new Error("Exact integer transport failed");
const result = {
  per_record_cap_vnd: cap.toString(),
  number_max_safe_integer: Number.MAX_SAFE_INTEGER.toString(),
  max_guaranteed_cap_sized_records: (safe / cap).toString(),
  example_records: 9008,
  exact_total_vnd: exactTotal.toString(),
  json_number_total_vnd: parsedAsNumber.toFixed(0),
  rounding_delta_vnd: (BigInt(parsedAsNumber) - exactTotal).toString(),
  number_is_safe_integer: Number.isSafeInteger(parsedAsNumber),
  string_transport_preserves_total: exactAfterStringTransport === exactTotal,
  exact_bigint_formatted_vnd: new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" }).format(exactAfterStringTransport),
  scope: "Future aggregate serialization boundary. Current pilot finance UI formats individual bounded amounts; it does not compute a project-wide money total."
};
console.log(JSON.stringify(result, null, 2));
