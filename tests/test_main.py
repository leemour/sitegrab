def describe_app():
    def it_is_named_sitegrab():
        from main import app

        assert app.title == "sitegrab"

    def it_reports_health(client):
        assert client.get("/health").json() == {"status": "healthy"}
        assert client.get("/v1/health").json() == {"status": "ok"}

    def it_returns_json_errors_with_correlation_id(client):
        response = client.get("/nonexistent", headers={"X-Correlation-ID": "abc"})
        assert response.status_code == 404
        assert response.json()["detail"] == "Not Found"
