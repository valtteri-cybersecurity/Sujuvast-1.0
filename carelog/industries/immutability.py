"""Refuses a second __init__ call on the frozen dataclasses of the engine.

A frozen dataclass refuses attribute assignment, but its generated __init__
can be called again on an existing object and would replace every value, for
example change the defaults of an accepted industry. This protects against
accidental change by in-process code. It cannot stop hostile in-process code,
which can always call object.__setattr__.

This is an intentional copy of the helper of the customer profile engine. The
duplication keeps the packages independent: the industry engine must not
depend on carelog.profiles, so either package can be moved or released
without the other. A change to one copy should be reviewed for the other.
"""

from functools import wraps

REINITIALIZATION_ERROR = "industry engine objects cannot be changed"


def refuse_reinitialization(cls: type) -> type:
    """Wrap the __init__ of a dataclass so that it runs only once per object.

    Apply it above @dataclass. The dataclass must not use slots and none of
    its fields may have a class level default, so a new object has an empty
    __dict__ until __init__ has run.
    """
    generated_init = cls.__init__

    @wraps(generated_init)
    def guarded_init(self: object, *args: object, **kwargs: object) -> None:
        if len(self.__dict__) > 0:
            raise AttributeError(REINITIALIZATION_ERROR)
        generated_init(self, *args, **kwargs)

    cls.__init__ = guarded_init
    return cls
