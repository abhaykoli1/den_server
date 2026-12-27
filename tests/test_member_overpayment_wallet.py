def test_due_overpayment_is_credited_to_member_wallet(api_client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "AUTH_DISABLED", True)

    club = api_client.post("/api/clubs", json={"name": "Overpayment Test"}).json()
    member_response = api_client.post(
        f"/api/clubs/{club['id']}/members",
        json={"name": "Aman", "dueAmount": 6091.2},
    )
    assert member_response.status_code == 201, member_response.text
    member = member_response.json()

    response = api_client.post(
        f"/api/clubs/{club['id']}/members/{member['id']}/payments",
        json={"amount": 6100, "mode": "cash"},
    )

    assert response.status_code == 200, response.text
    updated = response.json()["member"]
    assert updated["dueAmount"] == 0
    assert updated["walletBalance"] == 8.8
    assert "₹8.8" in response.json()["message"]
    assert "wallet" in response.json()["message"]
