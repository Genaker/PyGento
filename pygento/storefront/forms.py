"""Forms of the pages => models. A mistake is said in words."""

from typing import Annotated

from fastapi import Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from pygento.storefront.magento_api import Refused

LABELS = {
    "firstname": "first name",
    "lastname": "last name",
    "postcode": "postal code",
    "telephone": "phone number",
    "email": "e-mail address",
    "region_id": "state",
}


async def sent(request: Request) -> dict:
    form = await request.form(max_files=0, max_fields=200)
    return {name: value for name, value in form.items() if isinstance(value, str)}


Form = Annotated[dict, Depends(sent)]


def read(model, form, **more):
    """The model from its fields of the form; the empty ones are left out"""
    values = {name: value for name, value in form.items() if name in model.model_fields and value != ""}
    try:
        return model(**values, **more)
    except ValidationError as problem:
        name = str(problem.errors()[0]["loc"][-1])
        raise Refused(f"Check the {LABELS.get(name, name)}.") from None


def go(path):
    return RedirectResponse(path, 303)


def is_htmx(request: Request) -> bool:
    return "hx-request" in request.headers
