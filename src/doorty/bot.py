"""
The bot that is started, on your own server and on Cloudflare.

This is the base bot. An addition works only if you apply it here:

    doorty.use(MyAddition())

"""

__all__ = ("doorty",)

from doorty.app import Doorty

doorty = Doorty()
