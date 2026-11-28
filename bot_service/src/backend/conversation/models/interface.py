from common.data_model import ExtendedEnum


class UserRoles(ExtendedEnum):
    customers: str = "customers"
    reservation: str = "reservation"
    onesource: str = "onesource"
    poweruser: str = "poweruser"
