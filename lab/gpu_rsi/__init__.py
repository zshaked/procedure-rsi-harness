"""Self-contained SageMaker GPU Pod RSI suite (`lab/gpu_rsi/`).

Zero external benchmark dependencies and zero Hugging Face downloads at runtime.
Runs Stages R1-R4 strictly against a local vLLM endpoint (`http://127.0.0.1:$PORT`)
and local `MODEL_PATH` weights.
"""
