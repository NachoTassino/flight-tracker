from .google_flights import GoogleFlightsSource
from .travelpayouts import TravelpayoutsSource
from .serpapi import SerpApiSource
from .ignav import IgnavSource

ALL_SOURCES = {
    s.name: s
    for s in (GoogleFlightsSource, TravelpayoutsSource, SerpApiSource, IgnavSource)
}
