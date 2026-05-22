import pytest
from src.sdk.decorators import task


class TestTaskDecoratorTimeout:
    def test_rejects_zero_timeout(self):
        with pytest.raises(ValueError, match="positive number"):
            @task(timeout=0)
            async def my_task():
                pass

    def test_rejects_negative_timeout(self):
        with pytest.raises(ValueError, match="positive number"):
            @task(timeout=-10)
            async def my_task():
                pass

    def test_accepts_positive_timeout(self):
        @task(timeout=60)
        async def my_task():
            pass
        assert my_task.__task_config__["timeout"] == 60

    def test_accepts_default_timeout(self):
        @task()
        async def my_task():
            pass
        assert my_task.__task_config__["timeout"] == 300
