"""The YoLink cloud client: one token reused, renewed when refused, and
YoLink's errors told apart (unreachable vs. credentials refused)."""

from __future__ import annotations

import pytest

from custom_components.yolink_hub.api import (
    YoLinkApi,
    YoLinkAuthError,
    YoLinkCloudError,
    _token_error_detail,
)

from .conftest import HUB_ID, SECRET, UAID, FakeYoLink, Resp


def client(cloud: FakeYoLink, secret: str = SECRET) -> YoLinkApi:
    return YoLinkApi(cloud, UAID, secret)  # type: ignore[arg-type]


async def test_token_reused() -> None:
    cloud = FakeYoLink()
    api = client(cloud)
    for _ in range(3):
        assert (await api.get_state("Hub", HUB_ID, "x"))["code"] == "000000"
    assert cloud.issued == 1
    devices = await api.device_list()
    assert [d["deviceId"] for d in devices][0] == HUB_ID


async def test_token_renewed_near_expiry() -> None:
    cloud = FakeYoLink()
    cloud.token_replies = [Resp(200, {"access_token": "short", "expires_in": 0})]
    api = client(cloud)
    await api.get_state("Hub", HUB_ID, "x")
    await api.get_state("Hub", HUB_ID, "x")
    assert [token for _, _, token in cloud.calls] == ["short", "t1"]


async def test_replaced_token_renewed() -> None:
    """Another client (the setup form, say) got a newer token: the old one is
    refused once, then a fresh one works."""
    cloud = FakeYoLink(only_newest=True)
    api = client(cloud)
    await api.get_state("Hub", HUB_ID, "x")
    await client(cloud).get_state("Hub", HUB_ID, "x")
    assert (await api.get_state("Hub", HUB_ID, "x"))["code"] == "000000"
    assert [token for _, _, token in cloud.calls][-2:] == ["t1", "t3"]


async def test_token_refused_once_then_given() -> None:
    cloud = FakeYoLink()
    cloud.token_replies = [Resp(200, {"code": "010000", "msg": "Service busy", "access_token": None})]
    assert (await client(cloud).get_state("Hub", HUB_ID, "x"))["code"] == "000000"
    assert cloud.issued == 1


async def test_credentials_refused() -> None:
    with pytest.raises(YoLinkAuthError, match="Invalid client") as err:
        await client(FakeYoLink(), "wrong").device_list()
    assert "wrong" not in str(err.value)  # never the secret


@pytest.mark.parametrize(
    ("token_reply", "match"),
    [
        (Resp(503, {}), "HTTP 503"),
        (Resp(200, ValueError("not JSON")), "not JSON"),
    ],
)
async def test_token_request_fails(token_reply: Resp, match: str) -> None:
    cloud = FakeYoLink()
    cloud.token_replies = [token_reply]
    with pytest.raises(YoLinkCloudError, match=match):
        await client(cloud).device_list()


async def test_unreachable() -> None:
    with pytest.raises(YoLinkCloudError, match="unreachable"):
        await client(FakeYoLink(down=True)).device_list()


async def test_api_errors() -> None:
    cloud = FakeYoLink()
    api = client(cloud)
    cloud.revoked = True
    with pytest.raises(YoLinkCloudError, match="Access token rejected"):
        await api.get_state("Hub", HUB_ID, "x")
    cloud.revoked = False
    cloud.queue[HUB_ID] = [Resp(500, {}), Resp(200, ["not", "a", "reply"])]
    with pytest.raises(YoLinkCloudError, match="HTTP 500"):
        await api.get_state("Hub", HUB_ID, "x")
    with pytest.raises(YoLinkCloudError, match="unexpected reply"):
        await api.get_state("Hub", HUB_ID, "x")
    cloud.device_list_reply = {"code": "020104", "desc": "Busy"}
    with pytest.raises(YoLinkCloudError, match="020104"):
        await api.device_list()


def test_token_error_detail() -> None:
    assert _token_error_detail("<html>") == "'<html>'"
    assert _token_error_detail({"access_token": None, "client_secret": "x"}) == "empty reply"
    assert "busy" in _token_error_detail({"msg": "busy", "token": "t"})
