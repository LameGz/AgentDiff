from invoice_core import reconcile_events
assert reconcile_events([{"id":"a","account":"客户","amount":"0.10"},{"id":"b","account":"客户","amount":"0.20"}]) == {"balances":{"客户":"0.30"},"applied":2,"duplicates":0}
print("smoke passed")
