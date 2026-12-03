"""The versioned knowledge base the rules read (knowledge/antimicrobials.json)."""
from __future__ import annotations

import json
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / "knowledge" / "antimicrobials.json"


class Knowledge:
    def __init__(self, data: dict):
        self.version = data["version"]
        self.agents = data["agents"]
        self.products = data["products"]
        self.ade_agents = {k: v for k, v in data.get("ade_agents", {}).items() if not k.startswith("_")}
        self.ade_products = data.get("ade_products", {})
        self.ade_conditions = {k: v for k, v in data.get("ade_conditions", {}).items() if not k.startswith("_")}
        self.tests = data["susceptibility_tests"]
        self.organisms = data["organisms"]
        self.specimens = data["specimens"]
        self.conditions = data["conditions"]
        self.thresholds = data["thresholds"]
        self.listeria_risk_factors = {k: v for k, v in data["listeria_risk_factors"].items() if not k.startswith("_")}
        self.rules = data["rules"]
        self.why = {k: v for k, v in data.get("why", {}).items() if not k.startswith("_")}
        self.labs = {k: v for k, v in data.get("labs", {}).items() if not k.startswith("_")}
        self.interactions = {k: v for k, v in data.get("interactions", {}).items() if not k.startswith("_")}
        self.result_codes = {k: v for k, v in data.get("result_codes", {}).items() if not k.startswith("_")}

    @classmethod
    def load(cls, path: Path = DEFAULT) -> "Knowledge":
        return cls(json.loads(path.read_text()))

    def display(self, agent: str) -> str:
        return (self.agents.get(agent) or self.ade_agents[agent])["display"]

    def drug_class(self, ade_agent: str | None) -> str | None:
        return self.ade_agents.get(ade_agent or "", {}).get("class")

    def has_ade_condition(self, icd10: str | None, name: str) -> bool:
        return bool(icd10) and any(icd10.startswith(p) for p in self.ade_conditions.get(name, {}).get("icd10_prefixes", []))

    def ade_label(self, ade_agent: str | None) -> str | None:
        """The drug's own label among the citations, for rules that cite the labels of the drugs involved."""
        return self.ade_agents.get(ade_agent or "", {}).get("label")

    def is_heparin(self, ade_agent: str | None) -> bool:
        """Heparin or a low-molecular-weight heparin given as a dose (not a lock flush): the exposure behind HIT."""
        return bool(self.ade_agents.get(ade_agent or "", {}).get("heparin"))

    def systemic_anticoagulant(self, ade_agent: str | None) -> bool:
        return bool(self.ade_agents.get(ade_agent or "", {}).get("systemic_anticoagulant"))

    def has(self, agent: str, flag: str) -> bool:
        return bool(self.agents.get(agent, {}).get(flag))

    def susceptibility_agent(self, loinc: str) -> str | None:
        return self.tests.get(loinc, {}).get("agent")

    def organism_in(self, code: str | None, group: str) -> bool:
        return group in self.organisms.get(code or "", {}).get("groups", [])

    def condition_of(self, icd10: str | None) -> list[str]:
        if not icd10:
            return []
        return [name for name, c in self.conditions.items()
                if any(icd10.startswith(prefix) for prefix in c["icd10_prefixes"])]

    def display_condition(self, name: str) -> str:
        return self.conditions[name].get("display", name.replace("-", " "))

    def listeria_risks(self, icd10: str | None) -> list[str]:
        """The Listeria risk-factor groups a problem code falls in (knowledge listeria_risk_factors)."""
        if not icd10:
            return []
        return [name for name, g in self.listeria_risk_factors.items()
                if any(icd10.startswith(prefix) for prefix in g["icd10_prefixes"])]
