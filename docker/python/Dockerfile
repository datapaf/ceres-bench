FROM python:3.12.4-slim
# numpy: the EvalPlus `+` tests (evalperf correctness) compare floats with np.allclose
RUN pip install --no-cache-dir flake8==7.1.0 complexipy==2.1.1 numpy==2.0.1
USER 65534:65534
