import os
from locust import HttpUser, between, task


class PublisherUser(HttpUser):
    wait_time = between(0.5, 2.0)

    def on_start(self):
        self.email = os.getenv("LOADTEST_EMAIL", "loadtest@example.com")
        self.password = os.getenv("LOADTEST_PASSWORD", "loadtest-password-123")
        self.client.post(
            "/auth/register",
            json={"email": self.email, "password": self.password},
        )
        self.client.post(
            "/auth/login",
            json={"email": self.email, "password": self.password},
        )

    @task(5)
    def health_live(self):
        self.client.get("/health/live")

    @task(3)
    def dashboard_summary(self):
        self.client.get("/posts/summary")

    @task(1)
    def auth_rate_limit_probe(self):
        # Exercises /auth/login; 401/429 are expected under burst load
        with self.client.post(
            "/auth/login",
            json={"email": "burst@example.com", "password": "wrong"},
            catch_response=True,
        ) as res:
            if res.status_code in (401, 429):
                res.success()
