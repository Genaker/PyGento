"""Login, a new account and the customer's orders."""

from contextlib import suppress

from fastapi import APIRouter, Request

from pygento.storefront.forms import Form, go, read
from pygento.storefront.magento_api import MagentoDown, Refused
from pygento.storefront.models import Login, NewCustomer
from pygento.storefront.pages import By, Show

ACCOUNT = "/customer/account"
LOGIN = "/customer/account/login"
account_pages = APIRouter(include_in_schema=False)


@account_pages.get(ACCOUNT)
@account_pages.get(ACCOUNT + "/")
def account(request: Request, by: By, show: Show):
    if not by.accounts or not by.token:
        return go(LOGIN)
    return show.page(request, by, "account.html", customer=by.accounts.get(by))


@account_pages.get(LOGIN)
def login_form(request: Request, by: By, show: Show):
    return go(ACCOUNT) if by.accounts and by.token else show.page(request, by, "login.html", form={})


@account_pages.post(LOGIN)
def login(request: Request, by: By, show: Show, form: Form):
    try:
        by.login(read(Login, form))
    except Refused as refused:
        by.say(str(refused))
        return show.page(request, by, "login.html", 422, form=form)
    return go("/checkout" if form.get("next") == "checkout" and by.quantity else ACCOUNT)


@account_pages.get(ACCOUNT + "/create")
def register_form(request: Request, by: By, show: Show):
    return go(ACCOUNT) if by.accounts and by.token else show.page(request, by, "register.html", form={})


@account_pages.post(ACCOUNT + "/create")
def register(request: Request, by: By, show: Show, form: Form):
    try:
        by.accounts.register(read(NewCustomer, form), by.store)
    except Refused as refused:
        by.say(str(refused))
        return show.page(request, by, "register.html", 422, form=form)
    try:
        by.login(read(Login, form))
    except Refused:
        by.say("Your account is ready. Confirm it with the link in our e-mail, then log in.", "good")
        return go(LOGIN)
    return go(ACCOUNT)


@account_pages.post(ACCOUNT + "/logout")
def logout(by: By):
    with suppress(Refused, MagentoDown):  # the browser forgets the token anyway
        by.logout()
    return go("/")
