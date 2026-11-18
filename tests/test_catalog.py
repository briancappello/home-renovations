import ifcopenshell.ifcopenshell_wrapper as wrapper
import pytest

from home_renovations.library import load_catalog
from home_renovations.spec.model import MOUNTS, UP_FROM, UP_TO

CATALOG = load_catalog()
IFC4 = wrapper.schema_by_name("IFC4")


def _predefined_values(ifc_class: str) -> tuple[str, ...]:
    entity = IFC4.declaration_by_name(ifc_class)
    attr = next(a for a in entity.all_attributes() if a.name() == "PredefinedType")
    return attr.type_of_attribute().declared_type().enumeration_items()


@pytest.mark.parametrize("ctype", CATALOG.values(), ids=lambda c: c.id)
def test_catalog_ifc_mapping_exists_in_ifc4(ctype):
    assert ctype.ifc.predefined in _predefined_values(ctype.ifc.ifc_class)
    if ctype.ifc.predefined == "USERDEFINED":
        assert ctype.ifc.object_type, "USERDEFINED types need an object_type"


@pytest.mark.parametrize("ctype", CATALOG.values(), ids=lambda c: c.id)
def test_catalog_entries_are_consistent(ctype):
    assert ctype.mount in MOUNTS
    if ctype.up:
        assert ctype.up.from_ in UP_FROM
        assert ctype.up.to in UP_TO
    if ctype.oriented:
        assert ctype.mount == "plan"
