"""Built-in Base mainnet (chainId 8453) USDC charity registry.

All addresses below are source-verified Endaoment Entity contracts deployed on Base
mainnet (`chainId = 8453`) for 501(c)(3) charities, EIP-55 checksummed, and paired
with official EINs and independent verification URLs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from credible_deals_infra.eth_anchor import (
    CHAIN_CONFIG,
    eth_rpc_call,
    is_valid_checksum_address,
    to_checksum_address,
)

BASE_CHAIN_ID = 8453
BASE_USDC_CONTRACT = to_checksum_address("0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913")
ENDAOMENT_DONATE_SELECTOR = "0xf14faf6f"  # donate(uint256)


@dataclass(frozen=True)
class CharityEntry:
    id: str
    name: str
    ein: str
    chain: str
    chain_id: int
    token: str
    token_contract: str
    base_contract_address: str
    endaoment_org_id: str
    settlement_method: str
    verification_url: str
    website_url: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


BUILT_IN_CHARITIES: tuple[CharityEntry, ...] = (
    CharityEntry(
        id="givewell",
        name="GiveWell",
        ein="20-8625442",
        chain="base",
        chain_id=BASE_CHAIN_ID,
        token="USDC",
        token_contract=BASE_USDC_CONTRACT,
        base_contract_address=to_checksum_address("0x89f0773035906c06a30de2e1af0017da5c47818d"),
        endaoment_org_id="0398457b-95e7-4964-9db8-f74173a4bfa7",
        settlement_method="endaoment_base_entity_usdc",
        verification_url="https://app.endaoment.org/orgs/20-8625442",
        website_url="https://www.givewell.org",
    ),
    CharityEntry(
        id="givedirectly",
        name="GiveDirectly, Inc",
        ein="27-1661997",
        chain="base",
        chain_id=BASE_CHAIN_ID,
        token="USDC",
        token_contract=BASE_USDC_CONTRACT,
        base_contract_address=to_checksum_address("0x21d0d88caf045a9a285fe7341abac0b6ba1647bb"),
        endaoment_org_id="d937a50f-336b-4f0a-8143-7b47b03d0988",
        settlement_method="endaoment_base_entity_usdc",
        verification_url="https://app.endaoment.org/orgs/27-1661997",
        website_url="https://www.givedirectly.org",
    ),
    CharityEntry(
        id="eff",
        name="Electronic Frontier Foundation Inc",
        ein="04-3091431",
        chain="base",
        chain_id=BASE_CHAIN_ID,
        token="USDC",
        token_contract=BASE_USDC_CONTRACT,
        base_contract_address=to_checksum_address("0xa104195e51ec7497e5d893f85820c4b8eebac3bc"),
        endaoment_org_id="a97b66da-034f-483f-a3f9-afda4727eb7a",
        settlement_method="endaoment_base_entity_usdc",
        verification_url="https://app.endaoment.org/orgs/04-3091431",
        website_url="https://www.eff.org",
    ),
    CharityEntry(
        id="amf",
        name="Against Malaria Foundation (US)",
        ein="20-3069841",
        chain="base",
        chain_id=BASE_CHAIN_ID,
        token="USDC",
        token_contract=BASE_USDC_CONTRACT,
        base_contract_address=to_checksum_address("0xa69520731d3c13d0ef44fa0329655fce8cfee654"),
        endaoment_org_id="1d903dfa-cfd1-4ea4-9fca-3987718e53ca",
        settlement_method="endaoment_base_entity_usdc",
        verification_url="https://app.endaoment.org/orgs/20-3069841",
        website_url="https://www.againstmalaria.com",
    ),
)

CHARITY_BY_ID: dict[str, CharityEntry] = {c.id: c for c in BUILT_IN_CHARITIES}


def list_charities() -> list[dict[str, Any]]:
    return [c.to_dict() for c in BUILT_IN_CHARITIES]


def get_charity(charity_id: str) -> CharityEntry:
    key = charity_id.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "against_malaria_foundation": "amf",
        "againstmalaria": "amf",
        "electronic_frontier_foundation": "eff",
        "give_well": "givewell",
        "give_directly": "givedirectly",
    }
    key = aliases.get(key, key)
    if key not in CHARITY_BY_ID:
        raise KeyError(f"Unknown charity_id {charity_id!r}; valid: {sorted(CHARITY_BY_ID)}")
    return CHARITY_BY_ID[key]


def verify_charity_registry(check_onchain: bool = False, rpc_url: str | None = None) -> dict[str, Any]:
    """Verify EIP-55 checksums and optionally confirm deployed contract bytecode on Base mainnet."""
    errors: list[str] = []
    checked: list[dict[str, Any]] = []
    if not is_valid_checksum_address(BASE_USDC_CONTRACT):
        errors.append("Invalid BASE_USDC_CONTRACT checksum")
    for c in BUILT_IN_CHARITIES:
        ok_addr = is_valid_checksum_address(c.base_contract_address)
        if not ok_addr:
            errors.append(f"{c.id}: invalid EIP-55 address {c.base_contract_address}")
        has_code: bool | None = None
        if check_onchain:
            code = eth_rpc_call("base", "eth_getCode", [c.base_contract_address, "latest"], rpc_url=rpc_url)
            has_code = isinstance(code, str) and code != "0x" and len(code) > 4
            if not has_code:
                errors.append(f"{c.id}: no deployed bytecode at {c.base_contract_address} on Base")
        checked.append({
            "id": c.id,
            "name": c.name,
            "address": c.base_contract_address,
            "checksum_ok": ok_addr,
            "onchain_bytecode_ok": has_code,
        })
    return {
        "ok": len(errors) == 0,
        "chain": "base",
        "chain_id": CHAIN_CONFIG["base"]["chain_id"],
        "usdc_contract": BASE_USDC_CONTRACT,
        "charities": checked,
        "errors": errors,
    }
