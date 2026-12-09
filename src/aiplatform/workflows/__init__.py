"""App-side workflows that call models only through the gateway (Stage 17).

They stand in for the hotel group's apps: the knowledge assistant (Project 1), the guest request agent (Project 2)
and, in Part D, review replies. Each one opens a workflow span, records retrieval and tool spans, and passes its
trace context to the gateway, so one request is one trace from the app to the provider.
"""
