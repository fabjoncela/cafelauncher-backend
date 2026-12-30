"""Private, single-owner CafeLauncher Home Remote dashboard for Tailscale Serve."""
import base64
import fcntl
from functools import wraps
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import http.client
import html
import ipaddress
import importlib.util
import sys
import json
import logging
import math
import os
import re
import secrets
import socket
import sqlite3
import stat
import struct
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

# Embedded static branding keeps dashboard.py deployment atomic.
# Notification assets are served on the private owner route only.
HOME_REMOTE_ASSETS = {
    "/home-remote.webmanifest": ("application/manifest+json", b'{"name":"Cafe Home Remote","short_name":"Cafe Remote","id":"/","start_url":"/","scope":"/","display":"standalone","background_color":"#0C1423","theme_color":"#0C1423","icons":[{"src":"/home-remote-icon-192.png","sizes":"192x192","type":"image/png","purpose":"any"},{"src":"/home-remote-icon-512.png","sizes":"512x512","type":"image/png","purpose":"any"}]}'),
    "/apple-touch-icon.png": ("image/png", base64.b64decode(
        b"iVBORw0KGgoAAAANSUhEUgAAALQAAAC0CAMAAAAKE/YAAAAAwFBMVEX9/v/3+v32+v/2+v72+fyy+uJn9sBn9b"
        b"9/58NGY2wmMEEbMEwaMEEYKEAXJj4WJTwVJTkWJDsVJDoXIzcVIzoVIzkVIzcVIjgUIzcUIjgUIjcUITcUITYU"
        b"ITUTITYUIDMTIDYTIDUTIDQTHzQTHzMSHzMTHjMSHjMSHjISHjESHTERHTETHTARHTARHDARHC8RHC4QHC8QGy"
        b"4QGy0PGy8QGi0QGiwPGiwPGisPGSsPGSoPGCkOGCkOFygNFiYKEyWaecRqAAAK00lEQVR42tWcbVviOhOAI5RV"
        b"qCiCIg+HUuVFKGBxedFlD6X//189k7aUNu/hsGs6n72uvb2daZKZZFGdijt+3FPxkIlmFI/HeDrGcxT/O0a3+0"
        b"8avWO8vLy81m3FQN/A3GUzvypTI0M8v+IY1s+D/kbP6tTICObXY6hRI4M8K1MjkzxDDEZ1Pejv9wzQg2ldB9oA"
        b"z8A8GMqp0YWYH3W+dT0+8xDira4KbUZuRNDDSV0N2hzPCq6ReZ5xiPMaffvaTXsejkYjry6DNs0zQI9FrpGRnk"
        b"fj8XheF0Gb6HkspEaGeoaYcKmRqZ7Hk8nkva4N/RfX7iGLeTqdcqiRuZ4Bejq/04I2wDOO9zsNaCM886iR0Z45"
        b"1MiUPdLpWzfJMbOokYm5kWP2vOWdArRJnj2IGUmNjPc8gyCokWlrN4uZpEYF8Dybzec/7wTQRnqez/PUyNA1JS"
        b"nClPn9PUONCuH5HceJGhXEc44ambl2055xrB4paMM9Q/gJNSqO53ff97ePOWgjPeegfX+5XK6fMtBF8LxcJtTI"
        b"yD0SS3PMvFxChiCT124yN5aJa1QwzzhWqGiecSDD127a8/LjAxXPM0AXz/PHCpm/dpOeVzS0+Z5p6AJ4pqANXb"
        b"vzzAR0ITwT0MXwnIc2by/KKEICuiies9DCPVLz+Fs8ZaIDkcGP4rnbh+j1GcyO47ruIIrkw5eJtyimJ2iu5tVq"
        b"jdQ8v+DAQ2uIiShAFvxz/oTOjd58k8QXEbtj7H+OFDyvU2jxXrR5qxtj0vPzvlWThrN35Z5TaKHnh4l9rRc/qk"
        b"En77kV1iqWNCq10JV6PkKLc+N+U/1x/UMjAHrXyXkGZguV0JUw4Acqt5ha7DmBlnw37ncArSX6+nbez3uuWsgq"
        b"S8OKqH2x5xha9q17mF/rQvu9vGfMXFKII7XIcwQtY27+U9eFxilNei6V1Kk5nk/Q0jUF6vCHfh3mPKNSuVQ6i5"
        b"rhGaDl6+D9Vjul7Y1zhHaegflKmZmkZnjOQ3PW7jPqsD86enZ6wGxpMOepWZ63WyTfbzxOzkjpdOnWZs5SMz1n"
        b"oXnMTy+32tBhAt0bhjfazCdqtuftJ5Lu6x587Tq0d06y3djfqH42GNQfbOjPFJq/Fz0jpRuzKKXb/uY85oi6dl"
        b"iwPafQgn7dAwUtXcWDbrRF2kwqFHOZnSsWg7r1tWQzJ9CiPf/TjEhpqfdqBN36atHMFkJMavqXu7JauyXBvI6Z"
        b"Y2hRX/RpSNYh1NnET2OTD3Cx9QfRVrTOYraqzD0plUYWugk9tucYWni2am7IOoQt3MNzEt1+pq/b6zlRvOIa/K"
        b"qxmGHvuTskEWaDpLZQNXTZniNo8XmwQae0vW3LzrDOvG6xmG/DlptE9rDl+iR1GaA9tmcMLTnDUtCw75x0Zedu"
        b"vHbTzDfTncPui74t8tRlZNWCJdszQMvO3U8Tqg4zzLxzd4uChr3yzX7j8FoFbh4a/iiHJcfz5xeSMTPqMGhI+x"
        b"sO9efGf++py+sjLXaQTuV8HbrkmnJkjqEF/Y0Gow4TaEFf1J3f5xjgz30FhTXitmTcaIuSPcLglGZ7jqFFPRlW"
        b"HW7asj6Ss69d5T1b1bAt6Ndh6HzUwgXHcwQt7CNx61DYR2oTKY3FtUR9pMWuVs3HYrvieP71C8l6X0OqDmddWb"
        b"9u3CJSGhJ67wr7oov8ZzsMV1zPAC1mbnPqUNKvG2wqxAfs7udI3K9bLLxFNvief+2Q2HNzQ6V0ddtodKjAfbzX"
        b"E3ON+BZUQlerL8r2HEPvUmhOX7QR0HUY7gJmhP5r0hfFKV0mUtrR6ouuBZ5TaF4vt7Gl6rDKDXvrxL3cFqMO3T"
        b"M1M5gTaH7/maxD0WY6gsbdZ2JpKZes2u5NdTbBW7u/ktw4QnOZOxP18yF8VpKe+WjeIlN6e0HPMTTfc1Oj5QGf"
        b"FSfu8ztBfmmJ1uTLeY6gBTPNZqADHTrxbKLHTulLecbQonlKU+NQC2fwQTxPaZNLy1UNoC/mGaAls2ONlO5Mkx"
        b"nQaFfJbzOt1sq7nOfdbySaWz3PNOqwGvQT5q8avc2cqXleKXj+nUIzPevVYdiPZ20Oa2m5oOcUmj0fbARaKd2P"
        b"Z5oOqw4v6PkIzZlpNrcaKd3wB/FM06GPe/vpf1+7T8wxNHcO+6QBHQwm0ex4NG9bxHHva3ZJzzE0j7k9s8l9KT"
        b"8gpePZsbuvWSWyDi/pOYLmem7SpxZ+wFc6hmam9H8qwh0NzZ/RU3UIOfBCjpWT5Xk+P87oqYO4VQtGEs8fGD+O"
        b"CF/oGaAF95HaW7qL15HehRjt86eWK4B2JZp3xFlrJ2T+F/HvQnRfGxQ0HsSK79eNiFMLzung3RN5Xoa1Sj6q4Y"
        b"JTg5g5hmbfF237NjWI9buy+6Lk0hJX4sgTeKb7Bxia6zmG5tw5YXQP+kPpPUaH7uLFpcj/bkQtsUxcWfXDmu85"
        b"gubdr6PrELJDer+OqsPjQs6dHa8WIbHBqoQfn3zPGJp7t4dZh9L7ou6uRjV5oy6Xw/s+uyH9YV8IPAM09x5jd3"
        b"hPtzw60nuMnsuYhMMnpJqdeGdEA3OrQm2wFgLP/+4R9w5VmxzF4Tp0FO594fk9OVeGX6MWOl4S2aYMeCZHBvCj"
        b"H0zPMfQ+habvizLq0FG5L+rNWowpLZ5Whcwgswl+cifKjX0KzbirxqjDoKd2v85hU99UbhhhUdMWSGmR5yM063"
        b"5dd8OoQ8X7dQ5zesGJMv2pWYg8J9DMO4GTu2ueafl9USY1O8rUBBFSWuQ5hmYyd7d0HW4c1XuMnheeOWGGM4O7"
        b"/xR5jqDZdy879BZv8KZ+X9R7D8+d5d+wRBPQnPuinZCuw67GfVHPP5xFHaW0EBmgOW9qXjh1qP6mZvTlVfSpQb"
        b"QbfIqZ2dDA3J8wRgBdrbce7t7RpcbDxvAgY94jztslVh2uHL23S25Q06OO9ii/1zJmFnQ0A2LU4eub7psaN6xZ"
        b"GtRWCZjXUs/7AHHubHcY66Gj+dYDD4+JY4w4nWFX9aHAnEKTd+P7PqMO9d8uuYzNk4hZ9t2ImI/Q5N34/vyW2z"
        b"PXelMD1FeWUuB9oBpzAk29QejAFo+I2+3gnLce9AGQE7ALXIjW7hNzDE2/QehvbHJ25UzPe7sE1ErhpguhxHMM"
        b"zXrr0ffDILftDcbnvqlZhEqxXyt6jqDZbz360Rz2NJJ1zn/r4Z5iwY9PVc8Y+m+9XdLqi4o8A/RffFOj0RcVec"
        b"5A//G3S+IZvRw6oKEL5DmF/iPvu8+ZAakwJ9B/7N2x1kxTlTmGLpbnGLpgniPoP/nu+E94xtCF8wzQxfMcHFBh"
        b"1u4T8wEVzzMBXQzPAD0oytp9Yj6g+rBongHaro8L5hlD27Fro/eiNHREXSDPMbRdHxm/R8oyx9BAPTR+7T6Q0E"
        b"A9KoznFBryujCeT9AxtclrNws6oi6E5yw0zutCeM5BA/XY4LWbAw0rehE8E9AxtemeSWignpq6dvOh7fpkarpn"
        b"GtquTz3DPTOgc9Sm7EWl0BlqMz0zoY/UnnnfOgG0bY9n5q3dUmhMbaxnLrQ9XhjrmQ8N1KZ6FkDbU99QzyJoTG"
        b"2kZyE0UJu0ditCY2oDPUug7fnSQM8y6JTagLVbHTqhNsqzHDqiNsvzIZRCA/X370XzzArQ9mTpG+VZCdqerkz5"
        b"1iX/p5AKdJb6+9buzP+DpASdUhvhWRXanq7N8awMHbk2xLM6tO19mOI5DP8PinVulbfB55EAAAAASUVORK5CYI"
        b"I="
    )),
    "/home-remote-icon-192.png": ("image/png", base64.b64decode(
        b"iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAMAAABlApw1AAAAwFBMVEX+///3+v32+v/2+v72+f20+uNn9sBn9b"
        b"9ho5UbME0bMEwYKEAXJj4ZJTkWJTwWJTsVJTkWJDsVJDoXIzcVIzoVIzkVIzgVIjgUIzcUIjgUIjcUITcUITYT"
        b"ITYUIDMTIDYTIDUTIDQTHzQTHzMSHzMTHjISHjMSHjISHjESHTERHTERHTASHDIRHDARHC8RGzERHC4QHC8QGy"
        b"4QGy0PGzAQGi0QGiwPGiwPGisPGSsPGSoPGCoOGCkOFygNFiYKEiXE1vytAAAKbElEQVR42tWcC3PayBJG2w7Y"
        b"SDi2A2sgMigYLB6WDcRAvCwP/f9/dWf0Qmh6XoqqrqZrq3a3dpM6R9GnkXp6DE227gR1j9SPTLWi+iepp7S6Yf"
        b"1My3Gc57T6Sf0iNbqzbOUCPf47Cf+PHP8/Of6uhJ8KDIevGgZQues/HGoZQBX5dQygkvwaBlBNfnUDqCi/sgFU"
        b"lX/4omYAFeV/ITW9t7QEqsY/GqkYQIX5lQygyvwqBlBpfgUDqDb/aDR7sBQEKss/Ho8lBlB1/tfXN6EBVJ5fYg"
        b"DV5ycGLUsgUH3+14nAAEzgn0x8rgEYwT+dcg3ADH5qYFt6AtXiJwY/UQMwhZ9nAMbwcwzAHH5i4LAGYBA/agAG"
        b"8c9ms8Vz3gCM4p/PGQMwi581AMP4icHgwgBM4397+31hAMbx5wzAPH7fzxqAgfwXBmAif9YAjOQnBsPYAMzk9/"
        b"3PUWQAZvJ/fHx8jkMDMJV/sViHBmAsf2wA5vITg1fbAoP5icEo+hMwlX+xWL2C0fzEAMzmXyxAOr9Raf7VCu7N"
        b"5kcFTOL/BMP5EQGz+FkBw/gZAdP48wLG8ecEzOO/FDCQ/0LARP6sgJH8GQEJ/4+HqMK/P2ar9RT/751z/ezRGm"
        b"D8w3a7fR507btojVX516DI3/q1zNQm/YfNZovUbruntRyw/N2vQKWmMzX+VEDKb1v6Zb8P8vztQO03OvyeKfEn"
        b"ArL7/2HbuNEva9/L8X8PrBqoVCOYzVT4YwFpflvPjZtbzbq5bU4G+etP+GsqFRtI+SMBOf8v+1ZfoLF1MP5rlY"
        b"oM5PyhgPz5+bC0tPmJQNDL8TfgWo0/NphL+amAwvP/Yd8oIEAjcOYfdgn/lSp/ZDD3ZfxEQGX9elgWiYC9HGT4"
        b"+4S/ps4fGfi+hH8NiutvkQi8Z/mHuvx5A5z/QoDL3xoVynDQS/n7I8p/rVlZAw7/FlSuf7EMW8deyj/ZFeDPGv"
        b"D4MwKC+6dYhu1tP+H/OBTiPxtw+c8CovfPYhnuecnrz+alXow/MeDz/wGl9+enIhHYO8nr27Awf2Tw6XP5EwEh"
        b"f+u9YIaj5evQxPg5rxCowTEjkOOPBcTX/2HLZljlTc6Jll+cn/MShxpYwYzHHwlIvr+QDN80pPU4eYlePxH+2j"
        b"XU8YJviKwV+Dz+UED2/dja5AVubu+C/TEt9JMkjHAXfX2rXUFj506T78d5+v04Rla7GtQX3OsfCsj4u88P+Qjc"
        b"NPoPneSTstPrdHq5cnrh/dM/oPxArumYxSc1Y9c7mmKPy38W4H+/Ixkmj5iOwvd7f2Pz+Nuz7Ad8KjB3GYOzAM"
        b"b/B+T9h0c2wxkBUf+hi70/kFvCDvnx/gNjkGYY5U8ERP2TRyTD1qaj0D9pIwKE//uRz7/IC5A/r+ZhweX/Ann/"
        b"p7VkM9ycOArnX9yvOnJHb776gv6Pf6jnBOrhM4jDHwmI+1fPd2wE3rsK/SuXROCKvaE/XCG/nVvarsII8PhDAT"
        b"F/a4lE4NhR6L+RT2AkkGMRf3gHMQ0Kj89PBST9Q36GZf3DNpvHRtAeC/uHXmDlV0QSAT7/vyDtf3IzLOMfO0Eu"
        b"At+urIMr6X/6zIoo5P8XpP1bXobl/dupk89jrf0m7d96cXvUi8sV8p8FePxPv5pshpcd53nAFvU489NlOP8EDV"
        b"z9/rOQfwey/jma4aA/ecdrOUn75w4WgX7J/IkAv///uEcEnCa3HidJ/7+NraluyfyxgGD/Asuw6EPG2vfj/YuX"
        b"LyYCzS+vZP5IQLT/0kG+hwWfMbfN5UvMn3+TIxE4lM4fCoj4e6OmzufkTWMb87/288sYjYBbNj8VEO5/Pem1hG"
        b"i+YwF0GXPL5r8QwPbvWnotoRvr2I/37/rsm711dMvm34Fk/1FP4ObW3r7E+49vLvNa6fml82cE8P3TrlZPi7ym"
        b"JvunQ3YZo3dQ2fz/gZj/p26Gg0G8/9tHI1A6fyrA2b/WzbAVCtD96z66jJXOnwjw9t91MxxGINx/dw/IMjYtnT"
        b"8W4M4P6Ga4N435x19NZhk7vpbPHwnw5x+67w3dCETzDy66jJXPHwrw+QtkOJ7fwJex8vmpgGD+pLVhX0XFDd1h"
        b"PH+CLmPj8vmJgGh+5vHIfo2JJhx682R+ZjZmlrGpyvU/nzHxw/+wlvD/B8L5nw6TYXKX7Pkd3ZTfRZcxOf82/z"
        b"ue1mL+WIA3v+SMWIH9Y9y/TYo2WOJvynR+CVkF6rt4AEXE711Ou9h287gW8u9ByI+0dePtd8n8VRvt0Y5nYn4P"
        b"e3TNhfyhAHd+rMO0hJLtd9n8mBtgTUV6E4ny67G9VCtYCfmpAH/+DclwYzIYyvmZZSz9phc+f/yASf5sJ+a/EG"
        b"Dm97AMH3sK83vuyUL66uGfgYD/c92usY1dMf8ehPOHQ7YllJkfEMwfuujOwFWNvM/xn//o6j0X82cEWP4enmGl"
        b"nz8ww/c2anbWIM9v16+YF9iVmP8AguuPZbi5HCjNf449zu7M92M7M16Z9g/JX8x+IPnX78e1mD8VwOZXsQzPVe"
        b"dXvXlQRw12vElLZj+QRmAl4U8E0PlbNMOO6vytu53jBryN5Rr24J1J+GMBzvzwM5Zh5flhd+eiBry6riFb9CsJ"
        b"fySA8ztLLMOO+vyzi05J8Ectme18Evm1hD8U4Fz/3h7L8FBjfps8V2p/M6dSP0n5qQBv/rwTsBF4f9GaP3fVB0"
        b"XxQZuVjJ8IcOfne9i7tKM3P08NrmolCPD4DyD4+dUOJ8M68/+0xfut4LQZjYCMnwpw+LkZ1ju/4OqPW54nKuT8"
        b"RIB3/oKXYd3zF26RgUua4GZ6Awn4D8A9P9LDM6x/fqSIAeF3A1+BPyOQP//ioBkucP7lw9M1oC/ep5PK9T8cgX"
        b"t+Z9TBMlzk/I7v6xmEHw6HtRJ/KsDwOxsbGUfvFzp/5C90DGrfCP+fP2r8iQB7forN8C3dwCt2fsr72tXVTm7Q"
        b"8ZQr8vxX5Y8FkPNfNMP5HcilOy54/svbkVdTxaJDijtV/kgAO7/WX7IvvPH2UZHza+S1qKFYWvyhAH7+brANcv"
        b"23/ctfnL/zDoFqrTT4qQDv/KCT778N/ur8oJ9+P3reLC3yy/xskc/ktQ4/ERD8/Pnc/E9p5x/1+s9C/iP8H85v"
        b"lsl/FjCUPxUwlT8RMJY/FjCXPxIwmD8UMJmfChjNHwuYy38Es69/JGAy/wkM5ycCZvOfwHD+E4zM5j/B/cho/h"
        b"NY968m85/Ajg0M5ScCkYGp/FQgNDCVPxSgBqbyRwLEYGoofyxgW3dTM/kTgdTANP5UIDYwjv8sEBqYx58RIAYz"
        b"8/izAsTAG5vGfyFADN5M478UiA1M4s8JhAZG8ecFqIFR/IxAaGAQPytADHyD+BGBC4PK82MCGYPq86MCqYEB/L"
        b"iAbTV9Q/g5AqGBEfw8AWpgBD9XgBqYwM8XIAYLA/gFApFB1flFAqFB1fmFAsTgd9X5xQLUoOL8EoGMQUX5ZQKp"
        b"QVX5pQKxQWX55QKhQXX5A7kAMfisLr+KAF0PKsuvJEAMVlXlVxO4MKgWv6JAxqBi/KoC1GBVRX5lgdigcvzqAu"
        b"FdVD3+4H+dDnfqLyM2+QAAAABJRU5ErkJggg=="
    )),
    "/home-remote-icon-512.png": ("image/png", base64.b64decode(
        b"iVBORw0KGgoAAAANSUhEUgAAAgAAAAIACAMAAADDpiTIAAAAwFBMVEX9///3+v32+v/2+v32+fy1+uNn9sBn9b"
        b"9orp0jMEQbMEwaMEEYKEAXJj4WJTwWJDsVJDoXIzcVIzoVIzkVIzgVIjgUIzcUIjgUIjcUITcUITYUITUTITYU"
        b"IDUTIDYTIDUTIDQTHzYTHzQTHzMSHzMTHTQSHjMSHjISHTQSHTERHTETHS8RHTARHDARHC8RHC4QHC8QGy8QGy"
        b"4QGy0OGzAQGi0QGiwPGiwPGisPGSsPGSoPGCkOGCkOFygNFiYLFCWOVwn7AAAcI0lEQVR42u3df1vaShbA8bGg"
        b"AlKLW6soUFBUGhWstV7LvVDe/7vaJPwKIYGcyTkzk5kzf+xfu8/d536+hpMZSEQdvj5jrlP4+rJ3NeLrf6nra9"
        b"r6Fl+Xqau5WFep6zp1fV+sbrdXr2lYgv0N8ddUgGB/U/y73bt6AQJgfzJ/LQUI9jfHX0cBgv0N8tdQgGB/k/zV"
        b"FyDY3yh/5QUI9jfLX3UBgv0N81dcgGB/0/zVFiDY3zh/pQUI9jfPX2UBgv0N9FdYgGB/E/3VFSDY30h/ZQUI9j"
        b"fTX1UBgv0N9e/1lBQg2N9UfzUFCPY31t8v4LP2ANhfo3+v551qDoD9tfr3bgenWgNgf83+t+QFCPY32p+8AMH+"
        b"ZvtTFyDY33B/4gIE+5vuT1uAYH/j/UkLEOxvvj9lAYL9C+BPWIBg/yL40xUg2L8Q/mQFCPYvhj9VAYL9C+J/e0"
        b"tyMiTYvyj+/T5FAYL9C+NPUoBg/+L4UxQg2L9A/gQFCPYvkn//7vGUMAD2N97/DrsAwf7F8scuQLB/wfyRCxDs"
        b"XzR/3AIE+xfOH7UAwf7F88csQLB/Af0RCxDsX0R/v4AviAGwf+H8Hx6QChDsX0x/rAIE+xfUH6kAwf5F9fcLaC"
        b"AEwP6F9R8MnhtmBcD+av0xChDsX2B/hAIE+xfZP38Bgv0L7Z+7AMH+xfbPW4Bg/4L75yxAsH/R/QeDx7buANhf"
        b"p79/DejqDYD99fr714CuzgDYX7d/jgIE+9vgL1+AYH8r/KULEOxvh79sAYL9LfGXLECwvy3+cgUI9rfGfzB47q"
        b"kNgP3N8h948AIE+1vk78ELEOxvkz+8AMH+Vvn7BdyqCYD9zfT3vOGtigDY31R/YAGC/W3zhxUg2N86f1ABgv3t"
        b"84cUINjfQn9AAYL9bfTPXoBgfyv9Mxcg2N9Of7+AO4oA2L8o/o+PP+/wA2D/4vhnK0Cwv7X+mQoQ7G+vf5YCBP"
        b"tb7P/4vLcAwf42+z/vLUCwv9X+ewsQ7G+3/74CBPtb7r+nAMH+tvvvLkCwv/X+OwsQ7G+//64CBPs74L+jAMH+"
        b"LvinFyDY3wn/1AIE+7vhHxRQlwiA/W3xf34e/aqDA2B/e/yHw+FrHRgA+1vln1SAYH+H/BMKEOzvkv9waw4Q7O"
        b"+S/3AUL0Cwv1v+8QIE+zvmHytAsL9r/psFCPZ3zn+jAMH+7vlHCxDs76B/pADB/i76rwsQ7O+k/6oAwf5u+i8L"
        b"EOzvqP+iAMH+rvrPCxDs76x/WIBgf3f9Ry8vdcH+7voHCQj2d9l/NBLs77R/JAD2d9F/HQD7O+m/mgHY303/ZQ"
        b"Ds76j/IgD2d9V/HgD7O+sfBsD+7voHAbC/w/5+AOzvsv+LYH+n/X8J9nfaXyIA9rfJHx4A+1vlDw6A/e3yhwbA"
        b"/pb5AwNgf9v8YQGwv3X+oADY3z5/SADsb6E/IAD2t9E/ewDsb6V/5gDY307/rAGwv6X+GQNgf1v9swXA/tb6Zw"
        b"qA/e31zxIA+1vsnyEA9rfZf38A7G+1/94A2N9u/30BsL/l/nsCYH/b/XcHwP7W++8MgP3t998VAPs74L8jAPZ3"
        b"wf9NsL/T/qkBsL8b/mkBsL8j/ikBsL8r/skBUPkn/0++7l8Xi7W/kO3VTlrS/p356sXXViH7V1ofSv0TAyD7+7"
        b"+6ifzJ3sDXPXz9SFyPd5L+rZ+/c66PvcvzFPonBUB3/T8xZp3fyvlP6tV8a+//s/rJ+Jenzj8hALLr/9XJsTGr"
        b"Nr6Q8D+bVcr0qzL72Vfmvx0A2d//6XvtyJR1fOK1wf6d1qwixIEgXp9EcgE0/lsB0F3/T98rR4b8/R9VhnD/1u"
        b"B3RRyUS+SrnFgAkX88AML7v9OxQQFML8D+D/7ff7n0ScFKKoDKPxYAoX/j2+mxMQHUNgPI7P9JzdougMx/MwDK"
        b"/Z/GzYkpARwd117bBvtvF0DnvxEA6f7f6WvNmAvA8febNsx/qNQ/XgChfzQA2v1fo2bA6CdABv+zj0e1/psFUP"
        b"pHAiDe/z99rRg5AmTxn1UPFftHCyD1XwdA7N+4qhs0A46bMP+ycv91AbT+qwCoz/8a9zVzZsDTH23j/ZcFEPsv"
        b"AyA//w32AY0ZAVYXAJP9FwUMaP0XAdCf/xs5A5rtPy/gdUDqPw9Awfc/TJwBM/lX9PlHCiDzDwNQ4G/QDLg6Cc"
        b"rmLzT6LwsY0fkHAaj4/pdJM+DiJCijf1mn/6IAj87fD0DJ9/+MmgHDT4D9/p3Av1T69El7Ab88Mv83oeb7nybN"
        b"gOEIkMG/ZYJ/pgJy+GcIAOX7v1+MmQHnJ0H7/efH//r9MxSQx/9dKPH/n0kz4PebdgZ/dcf/eQvI5b83AJzv/x"
        b"s1A04vsvp/MmTtLCCf/74AkH7/YdIMWFsHkOp/ZpT/zgJy+u8JAOv3PyZ9Haw2bu71/zDLf0cBef13B4D2+6//"
        b"3VRMOgna5z+pGuafWkBu/50BIPqb83WwyvICkO6vc/sfVkB+/10B4P3+88urUdtARfRPLADBf0cAiL//NXAGLJ"
        b"x/QgEY/v8IFb//NmcGPDo+GbaL6b9VAIp/agCov///em9MAJXXnf7fDPaPFYDjnxYArr9JM2DwCbDj779isP9G"
        b"AUj+KQHgPv/DpBkwGAF2+YtPBvtHCsDyTw4A+fkvX4yZAcOToJ3+JaP9VwWg+ScGgP38ny8GzYDd2xujj/+zFf"
        b"CE5p8UAPrzn0yaAafNNP/bQvjPC3h7wvJPCADf36AZsJYWwPXDxJjj3wwFjJ+Q/LcDwH/+m1Ez4Pg6xX9WEeVP"
        b"xVh+AVh//9sBEDz/z6QZ8PRHt/D+QQHVWR/HPx4AxfMfDZoBK8kXgG/F8i8dlKuTJxz/WAAkz//8+gMYAN3DoS"
        b"qzpBHgW47j/1K+J4JJXgAO/2L5bwZA438PnAGPKjWqdTLsJm7/S//6u5zzkWBl2SnQQ/LfCIDm+b8N4AhwdPx5"
        b"9j7evaZya+Z1cY9//L/FSo4l+b2TXQFA/aMBED3/uQEcAY4qp4uHCp+nrgv4Cp8bjO5fqc5yLZkCghEgLQCwfy"
        b"QAqud/wwOYNtQ9/zun/2x81oqsTupKfFx066dMASVRPhuPkPzXAVD5f71qQEeAcaMI/uEDHR9buZ7/3pcpwP/c"
        b"SbkASPivAiB7/j98BqyFASjxz3H8Xw78H/o5n/8/eIUXkDoCyPgvA6B7/wN8Bjy5v1Tkfy3/629//K/MWv3c73"
        b"+QKCDYBvKw/BcBEL7/Az4C/FDmP5H+9bd/3ajMzjDe/wEuwB8BqtMRlv88AMr3v0jNgEr8O7/lr/8+Ao4/vIBg"
        b"BMDzDwOg9IfPgP4IoOb9P/4AKO1/iOY/HHqwApJHAFn/IADS9z9JzIDv52re/3QmuwHsEzyOW3jvf/J+Qf6fJA"
        b"Yg7e8HQPv+L/gMWL9vqnn/V2smtQMc3v79bmG+/6s/rZezPoogcRtI3v8fQfz+N/gIoMq/M/xcFiWJfThRGT92"
        b"UN//1gd8GCVtA+Xw3w4A+f1/EjPguZr3/7Vm1YOy3O1/p4/7/r8+4CMgYRsoj/+HoPX/enlZgc6A52re/yg1Ao"
        b"S3/2fI/iNvcggIID4C5PKPB4D9/s/GjxrSDIj+/s8zqV1Y/wO4hf3+T29cz/5htLUNlM8/FgD6+18bY6QZEN2/"
        b"Mzg7hG/Crm7/Md//6s2q5bLsNlBO/80A8N//izUD4r//N9wGKsne/qO+/xc6AmD6bwRA8P7nxivKDEjw/mf4Nl"
        b"B4+tsieP+zN5MeAXL7RwMg8P/6vX6MMANSvP8bOgJETn+x/T/OICNANID8/pEAKN7/Dp0Bj45rwws1738HbgOV"
        b"I7f/yO9/D0YAuW0gBP91ABT+EjPg5+0ZgMS/9xu0DVT+tL79R/YHjQAb20AY/n8Epb/EDLh9E0jif9caZ/+zC/"
        b"+9r27/sf3nAWRdB+ttIBT/ZQA0/hIz4NYIQON/14SMAKWDw9XtP7q/996CfLl8NQLg+C8CIPKXmAHjNwFE/rAA"
        b"gs2XMyL/0ej9DPRV8sUuAJL/PAAif4QZkMr/rvf7EPLBW/3dp/IfjX5Bvkg+wfUPA6Dyl5gBTzdnQEL/KuTW6/"
        b"CD0N+fAtJWwj8I2T8IgMw/9wxI5u9/AlRhX8FoEfrjP/81u78fAJ1/3hmQzh86AiwCsND/jyD0zzkDEvrfQbaB"
        b"wl9jdyz13xFAbv+cMyClP2gbyJ8BT4MZ0Er/saDzzzcDUvrDtoGCA7iOrf6pASD4Xzam8jMgqb/MCGCpf1oAGP"
        b"7Ni3vps2Baf2AA5eqsY6t/SgA4/jcnsmfBxP7QbaCT331b/ZMDQPFvNl7hPwttKvKHbgNZ658YAI5/Ez4DnnfC"
        b"B3m04Ssexk5/iW0ga/2TAkDyb8JnwNn1/f39j+xrwbA9oA0fdvlLzIDW+icEgOUvMQNen8itenydnD/s8AdvA0"
        b"371vpvB4DnD54BER8JOX8mcIo/aBvIHwHuHvvW+m8FgOYPngExHxB5HD4QMMX/rjUBbQOlfALY4R8PAM8fPAPi"
        b"vhlohz/OCGCJfywARH/wDIgawKyZ7g/fBurb678ZAKZ/81LfayKC1wKk+z/cfsC2gRK2Aazx3wgA0//q8l7bay"
        b"KCEaC3wz//NpA9/tEAUP2vvr7rHAF2+D9c594Gssg/EgCu/1VjrHMEaKX7P1xDZ8COxf7rAJD9r3TOgLVpK93/"
        b"oZNzG8gq/1UA2P6XN42KthGg9t5L978FbgMNhgOL/ZcBYPvrnQF7D71U/4cOdBuoY7P/IgB0/yut20DzESDZP+"
        b"cIYJv/PAB8f60z4HwESPEHBnCwuQ1knX8YAIG/3hnwv1a6/0Mftg10+jqw2T8IgMJf6wzY8Ho7/H+fgGbA6AXA"
        b"Qn8/AAp/rTNgxb8ApPoPOoBHcsVGABv9x4LEX/cMmO4/aEF/F96x2v9fQeKvdwb8r53uDwog+F34eGC1f2oA+f"
        b"w1zoBHx6ePvXT//uMd5Jlsh63lNpCl/mkB5PTXOQNWpu10/4HsNpCt/ikB5PTXOwPO2un+0BFgGYC1/skB5PXX"
        b"OgPWYleADX9gAMttIHv9EwPI7a9xBjw6PnntpfsPgNtAZ+E2kMX+SQHk97/6+q5vBNjtL7MNZLN/QgAI/pc3nw"
        b"0ZAWL+UttAVvtvB4Dgf3UBfU0E5ggQDSDuL7MNZLf/VgAY/hpnwPDLIOn+EttAlvvHA0Dx1zoD3j300v0ltoEs"
        b"948FgOOvdQZcfwJs+0tsA9nuvxkAkr/OGXA9AiT4S2wD2e6/EQCSv8YZMDICJPlLbAPZ7h8NAMtf5wxY6S1GgE"
        b"R/6DbQl98D2/0jAaD565wBlyNAij94G8h6/3UAeP4GzIDJ/hLbQNb7rwJA9L+81zgDhidBKf4S20DW+y8DQPS/"
        b"uhjqmwEbwZdB0vyltoEs918EgOl/da5xBgwuAKn+0G2giQP+8wBQ/a/PoY+Hw1vBCJDqL7MNZL1/GACu/3UT9m"
        b"iQo0oNbZ289tL9JbaB7PcPAkD3B70m4uj4dDaVXfE3Kg13+cNGgPB34fb7+wEg+1+fwx4NclRpNM8vElczbbWW"
        b"K/7E2J3+A9CDAUT57MOz3/9fge1/DZwB/cHtAuH5zzv2f9fbQKfAbSAH/LcDyOsPnQHjAZD5B9tAB7BnA5H7r/"
        b"8b6WvZA43/fwLbHzwD1jYCoPMHz4DTvkf99z9JX6s55+/8P/6OSfzjAWD4A2fAE6+txB8WQOolAPX6/7metj5v"
        b"rf6Ywj8WQH5/+Ax4cd9W4t8ftg4BAZTKB5WEKQDz+j+plgGrOnsi8N8MAME/1wxI6T/ofwCeDxneCCZcAzD//r"
        b"1ZVXzK+M7wA1Gu/n0j8N8IAMM/zwxI6u9/AgCeDzn/Qoj/V9eiu/4/BR9JpWwruCkh8Y8GgOKfYwak9QeOAKsC"
        b"+mT3fy9TyMlEJfoJgOcfCQDLX3YGJPYHbQOt/rWXTyZ9Kv8J6HmF0QAQ/dcB4PjLz4DU/qBtoOi/958ezf7PE+"
        b"DbKcHG9OyFwn8VAJK/9AxI7Q/bBtoo4NEj2f97Anwk+SPAPx9vFP7LALD8ZWdAcn+JEWBVQJ9k//dpJjcC4Pov"
        b"AkDzv256MjMgvb9sAMsC0P1fJmdSIwCy/zwARH/Yo0EWM6AC//7wrHwgE0Ap3BLEP/8JRoDs3045WI4A2P5hAH"
        b"j+8BEgmAEV+A8GD69yV4CggOqqALzzvyfY9xPPJm8k/kEAiP5+APARQIn/oP9T8jNgsR2Aff4LnAHnFwB8fz8A"
        b"TH+ZGVCN/8Drv/48lCxAlKuTPq7/y8tf+AxI4P+fQPVvds7BM6Aif89rjatl2QIOZ6+DEab/E/QnCk80/jsCkP"
        b"CXmAGHbVX+fgEz+QIqs1cP8fr/5vuXStlHgOAkiMR/IjD9JWbAh7Yy/3kBB9IFeB6a/0d4DgS5AFH5pwYg5Q+f"
        b"AWcXCv3zFtBC9Yf9s5+I/NMCkPOXngEV+QcFAC69298PQZr/gfcj0QCw/VMCkPSXnQGV+XteR7qAg93XgMz+/V"
        b"kVdjcyPwki8k8OQNJfdgZU6D+/BhyUpLcDMPyBk2jw9trxG5F/YgCy/pIzoFL/sICDcklyO2Ca8CLxYD0t1t4r"
        b"BNw/8glA4J8UgLQ/fAQIZkDF/p53Jr0l6P8pzj4S/rVPsq7pWOJOdBUAhX9CAPL+UjOgcn9v0J9IF1A5O6nnWC"
        b"f9igD/o8OTICr/7QBy+F/dfAfPgOr9/QJeZa8BJVHOucSnMvyfeTZ5o/LfCiCH/3XztQadAbsa/D2vP5Q/GBL5"
        b"Vknmgye4ABD5xwPI4//9YgqeAbs6/L1HvwDJg6FSziW3BfVE5h8LIJe/HwB0Bmzq8X98DB4WIleA8hWeBJH5bw"
        b"aQz//75Tt0Bmxq8vcLmBWkgOAkaPZG5r8RQE7/9o/TY+AM2NTl//jYKkgB4UkQnX80gJz+35tDnBlQif/js/zB"
        b"kOIAKqtPAAL/SAB5/eEzYPO+q83/8fm5BTqTNSAACv91ALn9kWZAZf7zAkqGFzA/CaLzXwWQ3//75RhhBlToPy"
        b"/goGT6CPDn3zc6/2UACP4oM6BS/7CAA7M/BVafAET+iwAQ/L+3EfYBFfsv5oAiBEDlPw8Aw7+LMAMq93/2pA+G"
        b"VAVwEI4AZP5hACj+3fwzoHp/v4BXo68BwUnQ9I3QPwgAx7/bzDsD6vB/fpb/xZCqbaAXSn8/ACT/3DOgHn/DCw"
        b"hHAEr/iUDy7+adAXX5+wVMTkzdFA6+hTb7h9J/FUBe/7wzoD5/vwBTjwX8v//PszdS/2UAuf27F7M8M6BO/+dn"
        b"Qw+Gguv/7IXWfxFAfn9/BsgxA+r1f37uGHgwFD6Z4l9q/3kAKP51+RlQt/9wGD5F0qgtwXLg/+eN2j8MAMHfvw"
        b"mEjQDRGVC//3DYMexgqCzCZwKQ+wcBYPjnmQFN8B8O+0YdDIXjP+393yoAFP8cM6AZ/uE1wJiDIXX+E4HjLz8D"
        b"muI/HJlzMKTQf0cAQH/JGdAc/5HnGVJAePuvyH8qUPylZ0CD/P0C3o0oILz9V+WfGgDMX3YGNMrfL+CX/gL23P"
        b"5j+6cFAPSXnAEN8/cL0H44vOf2H90/JQCov9wMaJz/aNSf1rVuCs9v/xX6Jwcg4S8xAxro7xeg9VhgPv7/Ueif"
        b"GADYX2oGNNJfbwEa/JMCgPvDvw7WvO+Z6T8vQM/B0J7bfxL/hAAk/GW+D2iqv74C9tz+0/hvByDj376/gM6ALW"
        b"P9gwJ0HAztuf0n8t8KQMa/2/ZOoDNgy1x/LQXMb//V+8cDkPIHbwP5M2DPYP95AUoPhvbd/pP5xwKQ84ePAK1B"
        b"z2T/RQHm3P7T+W8GIOkvsQ/YMtt/UYCyNb/9+6PBfyMAWf/2feP4CLLmAZjsP/KCB4kpW/r8owHI+ne7940aaJ"
        b"289gz3H42exr+qFTWrWtHnHwlA3r/bvZ1C1mxovr9/DXiZqVsvuvzXAeTx96eAzdVMW61wFcF/9PKy2KpI/cc9"
        b"oa03bf6rAPL5q3n/t2L/jM9/T1jvi/VP6qJ6/wfYfxkA+zvqvwiA/V31nwfA/s76hwGwv7v+QQDs77C/HwD7u+"
        b"w/FezvtP+OANjfBf/0ANjfCf/UANjfDf+0ANjfEf+UANjfFf/kANjfGf/EANjfHf+kANjfIf+EANjfJf/tANjf"
        b"Kf+tANjfLf94AOzvmH8sAPZ3zX8zAPZ3zn8jAPZ3zz8aAPs76B8JgP1d9F8HwP5O+q8CYH83/ZcBsL+j/osA2N"
        b"9V/3kA7O+sfxgA+7vrHwTA/g77+wGwv8v+U8H+Tvv/FezvtP8yAPZ31H8RAPu76j8PgP2d9Q8DYH93/YMA2N9h"
        b"fz8A9nfZ/69gf6f9MwTA/jb77w+A/a323xsA+9vtvy8A9rfc/6/osb/L/n9F/Zb9Hfb/K2r1O/Z3198PILUA9n"
        b"fAPwggpQD2d8E/DCCxAPZ3wn8eQEIB7O+G/yKArQLY3xH/ZQCxAtjfFf9VABsFsL8z/usAIgWwvzv+kQBWBbC/"
        b"Q/7RABYFsL9L/hsBhAWwv1P+mwH4BbC/W/6xANYFsL8b/vEAlgWwvyP+WwHMC2B/V/y3AwgKYH9n/BMCqNUHff"
        b"Z3xT8pgFrt+oH9HfFPDqDWfmB/N/xTAkgqgP1t9E8LYLsA9rfSPzWAeAHsb6d/egCbBbC/pf47AogWwP62+u8K"
        b"YF0A+1vrvzOAZQHsb6//7gDmBbC/xf57AggKYH+b/fcFUGsP2N9m/70BrApgfyv99wewKID97fTPEEBYAPtb6p"
        b"8lgFprwP62+mcKwL8GsL+l/tkCiBfA/tb4ZwxgswD2t8c/awDRAtjfIv/MAawLYH+b/LMHsCyA/a3yBwQwL4D9"
        b"7fKHBBAUwP6W+YMC8Atgf8v8YQHUuo/sb5c/MIB5Aexvjz80gKAA9rfIHxyAXwD7W+QPDyBDAexfHH+JAPYWwP"
        b"4F8pcJYE8B7F8kf6kAdhbA/oXylwtgRwHsXyx/yQBSC2D/gvnLBpBSAPsXzV86gMQC2L9w/vIB1LrP7F98/xwB"
        b"1BrP7F94/zwBxApg/yL65wpgowD2L6R/vgAiBbB/Mf1zBrAqgP0L6p83gEUB7F9U/9wBhAWwf2H98wfgF8D+xf"
        b"VHCCC9APY33x8jgLQC2L8A/igBJBfA/kXwxwmg1hixfzH9kQLYLoD9i+GPFUC8APYviD9aAJsFsH9R/PECiBbA"
        b"/oXxn+EFsC6A/YvjjxnAsgD2L5A/agDzAti/SP64AQQFsH+h/JEDqDV+sn+h/LEDWBXA/sXwRw9gUQD7F8QfP4"
        b"CwAPYvij9BAH4B7F8Yf4oA0gtgf+P8SQJIK4D9zfOnCSC5APY30J8ogKQC2N9Ef6oAtgtgfyP9yQKIF8D+ZvrT"
        b"BbBZAPsb6k8YQLQA9jfVnzKAdQHsb6w/aQDLAtjfXH/aAOYFsL/B/sQBBAWwv8n+1AHUGu/sb7I/eQC1+oj9Df"
        b"anD6BWf2V/c/0VBBAWwP6G+qsIoFb/9cL+hvorCcAvgP0N9VcTwN4C2F+Xv6IA9hTA/tr8VQWwswD21+evLIAd"
        b"BbC/Rn91AaQWwP46/RUGkFIA+2v1VxlAYgHsr9dfaQAJBbC/Zn+1AWwVwP66/RUHECuA/bX7qw5gowD21++vPI"
        b"BIAexvgL/6AGr1F/Y3x19DAIsC2N8I/9n/AYfh7BFU5f07AAAAAElFTkSuQmCC"
    )),
}

HOME_REMOTE_HEAD = """<link rel="apple-touch-icon" sizes="180x180" href="/apple-touch-icon.png">
<link rel="icon" type="image/png" href="/apple-touch-icon.png">
<link rel="manifest" href="/home-remote.webmanifest">
<meta name="apple-mobile-web-app-title" content="Cafe Remote">
<meta name="apple-mobile-web-app-capable" content="yes">"""

HOME_REMOTE_JS = """/* Refresh display only. Forms still use their original same-origin server handlers. */
(() => {
  "use strict";
  let timer, controller, failures = 0;
  let interval = 1000 * Number(document.body.dataset.refresh || 12);
  const route = location.pathname + location.search;
  const inlineRoutes = new Set(["/action", "/play-action", "/session-action", "/wake", "/do-all-stop"]);
  const feedback = new Map();
  let submitting = false;
  // Page-local observations use only the browser's monotonic clock.
  // "Pickup visible" is not the time that the Windows action started.
  function paintFeedback() {
    for (const out of document.querySelectorAll("[data-control-status]")) {
      const note = feedback.get(out.dataset.controlStatus)?.text || out.dataset.lastStatus || "";
      if (out.textContent !== note) out.textContent = note;
    }
    for (const timing of document.querySelectorAll("[data-control-timing]")) {
      const item = feedback.get(timing.dataset.controlTiming);
      const show = item?.resultMs !== undefined;
      timing.toggleAttribute("hidden", !show);
      if (!show) timing.removeAttribute("open");
      const lines = timing.querySelector("ul");
      const parts = !show ? [] : [
        ...(item.ackMs === undefined ? [] : [`Request accepted: ${item.ackMs} ms`]),
        ...(item.pickupMs === undefined ? [] : [`Pickup visible: ${item.pickupMs} ms`]),
        `Final status visible: ${item.resultMs} ms`
      ];
      if (Array.from(lines.children, row => row.textContent).join("|") !== parts.join("|")) {
        lines.replaceChildren(...parts.map(part => {
          const line = document.createElement("li");
          line.textContent = part;
          return line;
        }));
      }
    }
  }
  function readFeedback(next) {
    const rows = new Map([...next.querySelectorAll("#inline-receipts [data-receipt]")]
      .map(row => [row.dataset.receipt, row]));
    for (const item of feedback.values()) {
      if (item.text === "Sending…") continue;
      const row = rows.get(item.id);
      if (row && !item.done) {
        item.text = row.textContent;
        item.done = row.dataset.done === "true";
        if (item.started !== undefined) {
          const elapsed = Math.round(performance.now() - item.started);
          if (elapsed >= 0 && elapsed <= 900000) {
            if (row.dataset.claimed === "true") item.pickupMs ??= elapsed;
            if (item.done) item.resultMs = elapsed;
          }
        }
      }
    }
    paintFeedback();
  }
  // Request IDs deduplicate a single submission. A later deliberate click gets a new ID.
  function nextRequestId() {
    return btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))))
      .replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
  }
  document.addEventListener("reset", (event) => {
    if (event.target.closest("#session-shutdown-control")) {
      event.target.closest("details")?.removeAttribute("open");
    }
  });
  document.addEventListener("submit", async (event) => {
    const form = event.target, button = event.submitter;
    const key = button?.dataset.inlineAction;
    if (!key) return;
    const target = new URL(form.getAttribute("action"), location.href);
    if (target.origin !== location.origin || !inlineRoutes.has(target.pathname)) return;
    event.preventDefault();
    const previous = feedback.get(key);
    if (submitting || (previous && !previous.done)) return;
    const payload = new URLSearchParams(new FormData(form));
    if (button.name) payload.set(button.name, button.value);
    const id = payload.get("id");
    const stop = target.pathname === "/do-all-stop";
    const wake = target.pathname === "/wake";
    const item = {id: wake ? "" : id, text: "Sending…", done: false,
      started: wake || stop ? undefined : performance.now()};
    feedback.set(key, item);
    submitting = true;
    paintFeedback();
    const timeout = new AbortController();
    const deadline = setTimeout(() => timeout.abort(), 8000);
    try {
      const res = await fetch(target, {
        method: "POST", body: payload, headers: {Accept: "application/json"},
        credentials: "same-origin", cache: "no-store", redirect: "error", signal: timeout.signal
      });
      if (res.status === 403) {
        item.text = "Access unavailable. Check Tailscale.";
        item.done = true;
      } else {
        const ack = await res.json();
        if (!res.ok || !ack.ok) {
          item.text = ack.error || "Request not accepted.";
          item.done = true;
        } else {
          item.text = stop ? "Stop requested." : wake ? "Wake sent." : "Queued.";
          if (wake) item.id = ack.receipt;
          if (item.started !== undefined) item.ackMs = Math.round(performance.now() - item.started);
        }
      }
    } catch {
      item.text = wake ? "Wake not confirmed. Check the last power-on check."
        : "Request not confirmed. Check Activity before retrying.";
    } finally {
      clearTimeout(deadline);
      // An uncertain request isn't submitted again from this control; a later
      // refresh can still reconcile it against the same ID in Activity.
      if ((item.done || item.text === "Queued." || (wake && item.id)) && !stop) {
        if (key === "shutdown-pc") form.reset();
        if (["end-cs2", "shutdown-pc"].includes(key) && item.text === "Queued.") {
          form.closest("details")?.removeAttribute("open");
        }
        const field = form.querySelector('input[name="id"]');
        if (field && field.value === id) field.value = nextRequestId();
      }
      submitting = false;
      paintFeedback();
      schedule(0);
    }
  });
  const schedule = (delay = interval) => {
    clearTimeout(timer);
    if (!document.hidden) timer = setTimeout(refresh, delay);
  };
  const normalized = (el) => {
    const clone = el.cloneNode(true);
    for (const field of clone.querySelectorAll('input[name="id"]')) field.removeAttribute("value");
    for (const slot of clone.querySelectorAll("[data-control-status]")) slot.textContent = "";
    for (const timing of clone.querySelectorAll("[data-control-timing]")) {
      timing.setAttribute("hidden", "");
      timing.removeAttribute("open");
      timing.querySelector("ul").textContent = "";
    }
    return clone.outerHTML;
  };
  function refreshRecentJobs(panel, incoming) {
    const list = panel.querySelector(".jobs"), replacement = incoming.querySelector(".jobs");
    const announced = panel.querySelector("[data-jobs-announcement]");
    const note = panel.querySelector("[data-no-jobs]");
    const existing = new Map([...list.children].map(row => [row.dataset.activityRow, row]));
    const nextKeys = new Set();
    let cursor = list.firstElementChild, latest = "";
    for (const next of replacement.children) {
      const key = next.dataset.activityRow;
      nextKeys.add(key);
      let row = existing.get(key);
      let changed = !row;
      if (!row) {
        row = document.importNode(next, true);
      } else {
        const previousSummary = row.querySelector(".job-summary")?.textContent;
        const previousState = row.querySelector(".job-state").textContent;
        const previousHeader = row.querySelector(".job-row");
        const nextHeader = next.querySelector(".job-row");
        if (previousHeader.outerHTML !== nextHeader.outerHTML) previousHeader.replaceWith(document.importNode(nextHeader, true));
        const prior = row.querySelector(".job-summary"), updated = next.querySelector(".job-summary");
        if (prior && !updated) prior.remove();
        else if (prior && updated && prior.textContent !== updated.textContent) prior.textContent = updated.textContent;
        else if (!prior && updated) row.insertBefore(document.importNode(updated, true), row.querySelector("details"));
        changed = previousState !== row.querySelector(".job-state").textContent || previousSummary !== updated?.textContent;
        const details = row.querySelector("details"), nextDetails = next.querySelector("details");
        if (details && nextDetails) {
          // Keep the original toggle and its accessibility focus, even as evidence updates.
          const oldNotes = details.querySelector("ul"), newNotes = nextDetails.querySelector("ul");
          if (oldNotes.outerHTML !== newNotes.outerHTML) oldNotes.replaceWith(document.importNode(newNotes, true));
        } else if (details) {
          if (!details.open && !details.contains(document.activeElement)) details.remove();
        } else if (nextDetails) row.append(document.importNode(nextDetails, true));
      }
      // New rows normally prepend. Retain the focused row even if it would
      // otherwise move, then reconcile other rows around it.
      if (row === cursor) cursor = row.nextElementSibling;
      else if (!row.contains(document.activeElement)) list.insertBefore(row, cursor);
      if (changed && !latest) latest = row.querySelector("strong").textContent + ": " +
        row.querySelector(".job-state").textContent +
        (row.querySelector(".job-summary") ? ". " + row.querySelector(".job-summary").textContent : "");
    }
    for (const [key, row] of existing) {
      if (!nextKeys.has(key) && !row.querySelector("details[open]") && !row.contains(document.activeElement)) row.remove();
    }
    note.hidden = list.children.length > 0;
    if (latest) announced.textContent = latest;
  }
  function armCenterExpiry(panel, elapsed = 0) {
    for (const row of panel.querySelectorAll("[data-center-ttl]")) {
      const remaining = Number(row.dataset.centerTtl) - elapsed;
      const expire = () => {
        if (!row.isConnected) return;
        for (const value of row.querySelectorAll("strong")) value.textContent = "Unknown";
        const names = row.dataset.component === "starter" ? ["start-agent"] :
          ["pause-agent", "resume-agent", "restart-agent", "check-updates"];
        for (const button of panel.querySelectorAll("button[data-center-action]")) {
          if (names.includes(button.dataset.centerAction)) button.disabled = true;
        }
      };
      if (remaining <= 0) expire();
      else setTimeout(expire, remaining);
    }
  }
  const center = document.getElementById("control-center");
  if (center) armCenterExpiry(center, performance.now());
  async function refresh() {
    if (document.hidden || controller) return;
    controller = new AbortController();
    const timeout = setTimeout(() => controller?.abort(), 4500);
    try {
      const ids = [...new Set([...feedback.values()].filter(item => !item.done && item.id).map(item => item.id))];
      const headers = ids.length ? {"X-Cafe-Receipts": ids.join(",")} : {};
      const began = performance.now();
      const res = await fetch(route, {
        headers, credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal
      });
      if (res.status === 403) {
        for (const control of document.querySelectorAll('form button')) control.disabled = true;
        throw new Error("Owner access lost");
      }
      if (!res.ok || !res.headers.get("Content-Type")?.startsWith("text/html")) throw new Error("No update");
      const next = new DOMParser().parseFromString(await res.text(), "text/html");
      const seconds = Number(next.body.dataset.refresh);
      if (![2, 4, 12].includes(seconds)) throw new Error("Unexpected page");
      interval = seconds * 1000;
      failures = 0;
      document.getElementById("refresh-offline")?.setAttribute("hidden", "");
      for (const panel of document.querySelectorAll("[data-live][id]")) {
        const incoming = next.getElementById(panel.id);
        if (!incoming) continue;
        if (panel.id === "recent-jobs") {
          refreshRecentJobs(panel, incoming);
          continue;
        }
        if (panel.id === "control-center") {
          const active = document.activeElement?.dataset.centerAction;
          const updated = document.importNode(incoming, true);
          panel.replaceWith(updated);
          armCenterExpiry(updated, performance.now() - began);
          if (active) {
            const button = [...updated.querySelectorAll("button[data-center-action]")]
              .find(item => item.dataset.centerAction === active && !item.disabled);
            button?.focus({preventScroll: true});
          }
          continue;
        }
        if (panel.id === "home-status") {
          const currentStatus = panel.querySelector("[data-home-headline]");
          const nextStatus = incoming.querySelector("[data-home-headline]");
          if (currentStatus.textContent !== nextStatus.textContent) currentStatus.textContent = nextStatus.textContent;
          const currentHint = panel.querySelector("[data-home-hint]");
          const nextHint = incoming.querySelector("[data-home-hint]");
          if (currentHint.textContent !== nextHint.textContent) currentHint.textContent = nextHint.textContent;
          continue;
        }
        if (normalized(panel) === normalized(incoming) || panel.contains(document.activeElement)) continue;
        const current = panel.querySelector("select")?.value;
        const select = incoming.querySelector("select");
        if (select && current && [...select.options].some(option => option.value === current)) {
          for (const option of select.options) option.toggleAttribute("selected", option.value === current);
        }
        if (panel.matches("details[open]")) incoming.setAttribute("open", "");
        if (panel.id === "session-force-control" && panel.querySelector("details[open]") &&
            panel.querySelector('[name="close_id"]')?.value === incoming.querySelector('[name="close_id"]')?.value) {
          incoming.querySelector("details")?.setAttribute("open", "");
        }
        if (panel.querySelector(".more-controls[open]")) incoming.querySelector(".more-controls")?.setAttribute("open", "");
        panel.replaceWith(document.importNode(incoming, true));
      }
      readFeedback(next);
    } catch {
      if (!document.hidden) {
        failures++;
        document.getElementById("refresh-offline")?.removeAttribute("hidden");
      }
    } finally {
      clearTimeout(timeout);
      controller = undefined;
      schedule(failures ? 12000 : interval);
    }
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      clearTimeout(timer);
      controller?.abort();
    } else schedule(0);
  });
  schedule();
})();
"""

ACTIONS = {
    "open-steam": "Open Steam", "open-nvidia": "Open NVIDIA Control Panel",
    "open-cafe": "Open Cafe", "detect-pc": "Check Steam",
}
RESULTS = {"launch_requested", "detected", "not_found", "failed", "not_ready",
           "detected_steam", "detected_no_steam", "blocked_cs2"}


# These names mirror validation.PROFILE_CFG_FILES. This dashboard is
# deployed as a standalone module without the public API's imports.
PLAY_PROFILES = ("FabMode", "ArliMode", "BrileMode", "ArmlMode", "OliMode", "Provmode")
PLAY_ACTIONS = {
    "apply-profile": "Apply profile",
    "apply-graphics": "Apply game graphics",
    "play-exec": "Play + Exec",
    "do-all": "Do All",
    "logfc": "logFc",
    "rdyrepeek": "rdyrepeek",
}
CENTER_ACTIONS = {
    "pause-agent": "Pause Home Agent", "resume-agent": "Resume Home Agent",
    "restart-agent": "Restart Home Agent", "check-updates": "Check for updates",
}
CENTER_RESULTS = {
    "center_confirmed": ("Confirmed", "A fresh Windows check-in confirmed the requested Agent state."),
    "center_deferred": ("Deferred", "Windows could not meet the idle, desktop or permission checks."),
    "center_checked": ("Checked", "Windows completed verified release discovery. See Control Center for current update status."),
    "center_failed": ("Check failed", "Windows could not verify the update check."),
}
CENTER_COMPONENTS = {
    "cafe": "Cafe", "agent": "Home Agent", "controller": "Controller", "starter": "Starter",
}
CENTER_VERSION = re.compile(r"[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}\.[1-9][0-9]{0,8}")
CENTER_JOB_ID = re.compile(r"[A-Za-z0-9_-]{24,64}")
CENTER_UPDATES = {
    "available": "Verified update available", "no_candidate": "No newer verified release found",
    "checking": "Checking", "failed": "Check failed",
}
CENTER_START_STATES = {
    "queued": "Start requested. Waiting for Starter.",
    "claimed": "Starter received the request. Waiting for a ready Home Agent.",
    "observed": "Home Agent checked in ready.",
    "canceled": "Start was not confirmed.",
}


def center_report_rejection(data):
    """Fixed diagnostic reason only; never include submitted keys or values."""
    if not isinstance(data, dict) or set(data) != {"versions", "updates", "starter_version", "allowed", "receipt"}:
        return "center_shape"
    versions, updates, allowed, receipt = (data[k] for k in ("versions", "updates", "allowed", "receipt"))
    if not isinstance(versions, dict) or not versions.keys() <= {"cafe", "agent", "controller"}:
        return "versions_shape"
    if not all(isinstance(v, str) and CENTER_VERSION.fullmatch(v) for v in versions.values()):
        return "versions_value"
    if not isinstance(updates, dict) or not updates.keys() <= CENTER_COMPONENTS.keys():
        return "updates_shape"
    if not all(isinstance(v, str) and v in CENTER_UPDATES for v in updates.values()):
        return "updates_value"
    starter = data["starter_version"]
    if "starter" in updates:
        if not isinstance(starter, str) or not CENTER_VERSION.fullmatch(starter):
            return "starter_version_required"
    elif starter is not None:
        return "starter_version_unexpected"
    if not isinstance(allowed, list) or len(allowed) > len(CENTER_ACTIONS):
        return "allowed_shape"
    if not all(isinstance(a, str) and a in CENTER_ACTIONS for a in allowed):
        return "allowed_value"
    if len(set(allowed)) != len(allowed):
        return "allowed_duplicate"
    if receipt is not None:
        if not isinstance(receipt, dict) or set(receipt) != {"id", "result"}:
            return "receipt_shape"
        if not isinstance(receipt["id"], str) or not CENTER_JOB_ID.fullmatch(receipt["id"]):
            return "receipt_id"
        if not isinstance(receipt["result"], str) or receipt["result"] not in CENTER_RESULTS:
            return "receipt_result"
    return None


def valid_center_report(data):
    return center_report_rejection(data) is None


CENTER_POLL_REJECTION_CODES = frozenset({
    "center_shape", "versions_shape", "versions_value", "updates_shape", "updates_value",
    "starter_version_required", "starter_version_unexpected", "allowed_shape",
    "allowed_value", "allowed_duplicate", "receipt_shape", "receipt_id", "receipt_result",
    "poll_content_type", "poll_body", "poll_shape", "poll_ready", "poll_allowed_shape",
    "poll_allowed_value", "poll_allowed_duplicate", "poll_processing",
})


def device_v2_poll_rejection(data):
    """Closed diagnostic classification; retains the existing poll admission rules."""
    if not isinstance(data, dict):
        return "poll_body"
    if "center" in data:
        reason = center_report_rejection(data["center"])
        if reason:
            return reason
    expected = {"ready", "allowed", "center"} if "center" in data else {"ready", "allowed"}
    if set(data) != expected:
        return "poll_shape"
    if type(data["ready"]) is not bool:
        return "poll_ready"
    allowed = data["allowed"]
    if not isinstance(allowed, list) or len(allowed) > len(V2_ACTIONS):
        return "poll_allowed_shape"
    if not all(isinstance(a, str) and a in V2_ACTIONS for a in allowed):
        return "poll_allowed_value"
    if len(set(allowed)) != len(allowed):
        return "poll_allowed_duplicate"
    return None


def note_center_report_rejection(server, reason):
    # A device is already authenticated before this function is called.
    # Emit only closed, rate-limited codes to the service journal. No raw JSON,
    # addresses, headers, IDs, fingerprints, timestamps or authorization data.
    if reason not in CENTER_POLL_REJECTION_CODES:
        return
    try:
        now = time.monotonic()
        last = getattr(server, "center_rejection_log", {})
        if reason not in last or now - last[reason] >= 60:
            last[reason] = now
            server.center_rejection_log = last
            logging.warning("Cafe Center report rejected: %s", reason)
    except Exception:
        # Diagnostics must never change admission or acknowledgment behavior.
        pass


SESSION_ACTIONS = {"close-cs2": "Close CS2", "end-cs2": "End CS2 task",
                   "shutdown-pc": "Shut down gaming PC"}
SESSION_OUTCOMES = {
    "shutdown_requested": ("Shutdown requested", "Windows accepted a normal shutdown request. The PC being off is not confirmed."),
    "shutdown_unconfirmed": ("Shutdown outcome unknown", "Windows could not confirm acceptance. Check the PC before making another request. Cafe will not resend it."),
    "shutdown_rejected": ("Shutdown not accepted", "Windows rejected the normal shutdown request. Cafe did not force shutdown."),
    "shutdown_cs2_unverified": ("CS2 status unverified", "Cafe could not verify that CS2 was closed. No shutdown was requested."),
    "cs2_closed": ("CS2 closed", "Windows confirmed that CS2 closed normally. Cafe did not act on Steam or FACEIT."),
    "cs2_already_closed": ("Already closed", "Windows found no running CS2 in the agent's session."),
    "cs2_close_unconfirmed": ("CS2 didn’t close", "Windows could not confirm a normal exit. Cafe did not force the game to close."),
    "cs2_ended": ("CS2 task ended", "Windows confirmed that the selected CS2 task exited. Steam and FACEIT were not targeted."),
    "cs2_target_changed": ("CS2 instance unavailable", "The verified CS2 instance is no longer available. Cafe did not end a replacement."),
    "cs2_target_unverified": ("CS2 could not be verified", "Windows could not verify a single CS2 installation and process. Check it locally."),
    "cs2_access_denied": ("Windows denied access", "Cafe stopped without elevating or targeting another process."),
}
_SESSION_SHARED = {"cs2_target_unverified", "cs2_access_denied", "not_ready", "failed"}
SESSION_RESULTS = {
    "shutdown-pc": {"shutdown_requested", "shutdown_unconfirmed", "shutdown_rejected",
                    "shutdown_cs2_unverified", "blocked_cs2", "not_ready", "failed"},
    "close-cs2": _SESSION_SHARED | {"cs2_closed", "cs2_already_closed", "cs2_close_unconfirmed"},
    "end-cs2": _SESSION_SHARED | {"cs2_ended", "cs2_target_changed", "interrupted"},
}
SESSION_FORCE_SECONDS = 60
SESSION_CLOSE_COOLDOWN = 12
SHUTDOWN_COOLDOWN = 120

PLAY_RESULTS = {"completed", "partial", "skipped", "interrupted", "blocked_cs2", "not_ready", "failed"}
STEAM_BLOCKERS = {
    "steam_sign_in": "Steam is open but no signed-in session was found. Finish signing in on Windows.",
    "steam_not_found": "Cafe could not find Steam. Open it locally on Windows.",
    "steam_open_not_allowed": "Steam is closed. Open it on Windows or allow Open Steam in Home PC Remote Control.",
    "steam_other_session": "Steam is open in another Windows session. Open it in the session running Cafe.",
    "steam_desktop_locked": "Unlock Windows before asking Cafe to open Steam.",
    "steam_launch_unconfirmed": "Cafe could not confirm that Steam opened. Check Steam on Windows before retrying.",
    "steam_not_ready_in_time": "Steam did not become ready in time. Check whether it is still opening, updating, or waiting for a prompt.",
    "steam_closed": "Steam is closed. Open it on Windows and let it finish loading.",
    "steam_cs2_target_unverified": "Cafe could not verify the Steam session and a single CS2 config target. Check Steam and the CS2 installation on Windows.",
    "steam_cs2_running": "CS2 is already running. Close it on Windows before using Do All.",
}
PLAY_BLOCKERS = {
    "desktop_locked": "Unlock the Windows desktop, then wait for Cafe to check in.",
    "launcher_missing": "Cafe cannot find the paired launcher. Open Home PC Remote Control on Windows and check the active launcher.",
    "launcher_incompatible": "Update the paired Cafe launcher on Windows to use Play and FACEIT controls.",
    "do_all_incompatible": "Update the paired Cafe launcher on Windows to use Do All.",
}
PLAY_HINTS = PLAY_BLOCKERS.keys() | {"permissions"}
DO_ALL_REASONS = {
    **STEAM_BLOCKERS,
    "faceit_setup": "Set up the FACEIT account in Cafe on Windows, then retry.",
    "faceit_website_unverified": "Cafe could not verify the FACEIT website session. Finish signing in on Windows, then retry.",
    "faceit_wrong_account": "The FACEIT website is signed into a different account. Switch to the configured account on Windows, then retry.",
    "faceit_ac_unverified": "Cafe could not verify FACEIT Anti-Cheat. Open the client on Windows and confirm it is using the FACEIT account configured for this profile, then retry.",
    "faceit_ac_not_connected": "FACEIT Anti-Cheat was not connected. Connect it on Windows, then retry.",
    "faceit_manual_timeout": "Cafe stopped waiting for manual FACEIT sign-in. Finish signing in on Windows, then retry.",
}
PLAY_ENABLED = PLAY_ACTIONS.keys()
DO_ALL_REQUIRED = {"logfc", "apply-profile", "apply-graphics", "play-exec"}


def play_blocker_text(action, code):
    if code in PLAY_BLOCKERS and (code != "do_all_incompatible" or action == "do-all"):
        return PLAY_BLOCKERS[code]
    if code in {"permissions", "do_all_incompatible"}:
        return ("Enable Do All, logFc, and all three Play actions in Home PC Remote Control on Windows."
                if action == "do-all" else "Enable this action in Home PC Remote Control on Windows.")
    return "Play availability was not reported. Check the Windows desktop, launcher version, and permissions."

DO_ALL_STAGES = ("Checking Steam", "Verifying FACEIT session", "Applying profile", "Applying game graphics", "Starting CS2")
V2_ACTIONS = ACTIONS.keys() | PLAY_ACTIONS.keys() | SESSION_ACTIONS.keys()
DO_ALL_DETAILS = {
    "opening_steam": (0, "Opening Steam", "Cafe is asking Windows to start Steam."),
    "steam_started": (0, "Waiting for Steam sign-in", "Steam launch was requested. If Steam shows a sign-in prompt, finish it on Windows."),
    "steam_ready": (0, "Steam session confirmed", "Cafe found a signed-in Steam session."),
    "steam_already_running": (0, "Steam already open", "Cafe can use the existing signed-in Steam session."),
    "steam_ready_after_launch": (0, "Steam opened", "Cafe confirmed the signed-in Steam session after opening it."),
    "waiting_faceit": (1, "Waiting for FACEIT sign-in", "Finish FACEIT sign-in on the Windows PC. Cafe will recheck."),
    "waiting_faceit_ac": (1, "Waiting for FACEIT Anti-Cheat", "If Anti-Cheat needs attention, check on Windows that it is connected with the selected account."),
}
STEAM_FACTS = {
    "steam_started": "Steam launch was requested.",
    "steam_ready": "Steam sign-in was confirmed.",
    "steam_already_running": "Steam was already open and signed in.",
    "steam_ready_after_launch": "Steam opened and sign-in was confirmed.",
}
PINNABLE = {"open-steam": "Open Steam", "do-all": "Do All",
            "open-cafe": "Open Cafe", "open-nvidia": "Open NVIDIA Control Panel", "detect-pc": "Check Steam"}
DEFAULT_PINS = ("open-steam", "do-all")
PLAY_JOB_ID = re.compile(r"[A-Za-z0-9_-]{43}")
PLAY_CLAIM_TTL = {"logfc": 240, "do-all": 390}


def published_profile_revision(profile):
    if not isinstance(profile, str) or profile not in PLAY_PROFILES:
        raise ValueError("Choose an available CafeLauncher profile.")
    # Fixed, same-host public API endpoint. No caller-supplied host/path,
    # environment proxy, redirects, or user's credentials.
    con = http.client.HTTPConnection("127.0.0.1", 8090, timeout=1.5)
    try:
        con.request("GET", f"/v1/profiles/{profile}/bundle")
        with con.getresponse() as response:
            headers = response.headers.get_all("X-Profile-Revision", [])
            if (response.status != 200 or len(headers) != 1
                    or not re.fullmatch(r"[1-9][0-9]{0,18}", headers[0])):
                raise ValueError("Published profile revision is unavailable.")
            return int(headers[0])
    except (OSError, http.client.HTTPException):
        raise ValueError("Published profile revision is unavailable.") from None
    finally:
        con.close()


WAITING_FOR_CHECKIN = "Waiting for PC check-in"
WAKE_CHECKING = "Power-on sent; checking Tailscale reachability"
WAKE_REACHABLE = "PC reachable over Tailscale; Cafe not ready"
WAKE_UNCONFIRMED = "Power-on sent; PC reachability not confirmed"
WAKE_STATUSES = {WAITING_FOR_CHECKIN, WAKE_CHECKING, WAKE_REACHABLE, WAKE_UNCONFIRMED}


class DeploymentInfo:
    """Read the existing health-verified deployment marker, only for owner Settings."""

    def __init__(self, source, state):
        self.state = Path(state)
        self.cached_marker = None
        self.cached_info = None
        try:
            with Path(source).open("rb") as stream:
                contents = stream.read(512 * 1024 + 1)
            if len(contents) > 512 * 1024:
                raise ValueError("Unknown dashboard build.")
            # Compare the local Git blob identifier; this is a display check,
            # not a signing or trust decision.
            self.running_blob = hashlib.sha1(b"blob %d\0" % len(contents) + contents,
                                             usedforsecurity=False).hexdigest()
        except (OSError, ValueError):
            self.running_blob = None

    def read(self):
        if not self.running_blob:
            return None
        try:
            path = self.state / "verified-revision"
            if path.is_symlink():
                return None
            with path.open("rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or not 40 <= info.st_size <= 41:
                    return None
                marker = stream.read(42).decode("ascii")
            revision = marker.removesuffix("\n")
            if not re.fullmatch(r"[a-f0-9]{40}", revision):
                return None
            key = (revision, info.st_mtime_ns)
            if key != self.cached_marker:
                self.cached_marker, self.cached_info = key, None
                # The updater's local bare cache contains the verified revision.
                # Query the fixed path without a network request or repository checkout.
                env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                       "GIT_TERMINAL_PROMPT": "0"}
                blob = subprocess.run(
                    ["git", "--no-replace-objects", "--git-dir=" + str(self.state / "source.git"),
                     "rev-parse", "--verify", revision + ":home-remote/dashboard.py"],
                    capture_output=True, check=True, timeout=0.75, env=env,
                ).stdout.strip()
                self.cached_info = {"revision": revision[:12], "at": info.st_mtime} if (
                    blob == self.running_blob.encode("ascii") and info.st_mtime > 0
                ) else None
            return self.cached_info
        except (OSError, UnicodeError, ValueError, subprocess.SubprocessError):
            return None


def agent_about_headers(headers):
    build = headers.get_all("X-Cafe-Agent-Build", [])
    release = headers.get_all("X-Cafe-Agent-Release", [])
    readiness = headers.get_all("X-Cafe-Agent-Readiness", [])
    build = build[0] if len(build) == 1 and re.fullmatch(r"[a-f0-9]{12}", build[0]) else None
    release = release[0] if build and len(release) == 1 and re.fullmatch(
        r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[1-9][0-9]{0,8}", release[0]) else None
    if release:
        try:
            time.strptime(release[:10], "%Y.%m.%d")
        except ValueError:
            release = None
    pause = readiness == ["paused"]
    return build, release, pause


def parse_probe_peer(value):
    if not value:
        return None
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        raise ValueError("Set a literal Windows Tailscale IPv4 in CAFE_HOME_WINDOWS_TAILSCALE_IP.") from None
    if address not in ipaddress.IPv4Network("100.64.0.0/10"):
        raise ValueError("Windows Tailscale IPv4 must be within 100.64.0.0/10.")
    return str(address)


def ping_tailscale(peer):
    try:
        result = subprocess.run(
            ["/usr/bin/tailscale", "ping", "--tsmp", "--c", "1", "--timeout", "2s",
             "--until-direct=false", peer],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", timeout=3, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    # The CLI may exit zero for a local address without a peer reply.
    reply = rf"^pong from .* \({re.escape(peer)}(?:, [0-9]+)?\) via "
    return result.returncode == 0 and re.search(reply, result.stdout, re.MULTILINE) is not None


class WakeConfirmation:
    """One bounded, cancellable wake check; no network or SQLite work on the request thread."""

    def __init__(self, peer, ping=ping_tailscale, *, window=90, interval=3):
        self.peer = parse_probe_peer(peer)
        if self.peer is None:
            raise ValueError("A private peer address is required for wake confirmation.")
        self.ping = ping
        self.window = window
        self.interval = interval
        self._lock = threading.Lock()
        self._cancel = None
        self._state = "idle"

    @property
    def state(self):
        with self._lock:
            return self._state

    def start(self):
        with self._lock:
            if self._state == "checking":
                return
            cancel = threading.Event()
            self._cancel = cancel
            self._state = "checking"
        worker = threading.Thread(target=self._probe, args=(cancel,), daemon=True, name="home-wake-check")
        try:
            worker.start()
        except RuntimeError:
            self._finish(cancel, "unconfirmed")

    def cancel(self, report=None):
        with self._lock:
            if report is not None:
                report(self._state)
            if self._cancel is not None:
                self._cancel.set()
            self._cancel = None
            self._state = "idle"

    def _finish(self, cancel, state):
        with self._lock:
            # A heartbeat, revocation, or newer wake invalidates old results.
            if self._cancel is cancel:
                self._cancel = None
                self._state = state

    def _probe(self, cancel):
        deadline = time.monotonic() + self.window
        while not cancel.is_set() and time.monotonic() < deadline:
            if self.ping(self.peer):
                self._finish(cancel, "reachable")
                return
            cancel.wait(min(self.interval, max(0, deadline - time.monotonic())))
        self._finish(cancel, "unconfirmed")


def fingerprint(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def send_wake(mac, broadcast):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(b"\xff" * 6 + mac * 16, (broadcast, 9))


DEPLOY_GATE_VERSION = "1"


class UpdatingDashboard(RuntimeError):
    pass


def admitted(method):
    """Serialize new work with the updater; agent progress/results stay open."""
    @wraps(method)
    def run(remote, *args, **kwargs):
        if remote.admission_lock is None:  # In-memory fixtures have no updater.
            return method(remote, *args, **kwargs)
        try:
            file = remote.admission_lock.open("ab")
        except OSError as exc:
            raise UpdatingDashboard("Dashboard could not confirm availability. Nothing was started.") from exc
        with file:
            try:
                fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise UpdatingDashboard("Dashboard update in progress. Nothing was started. Try again shortly.") from exc
            except OSError as exc:
                raise UpdatingDashboard("Dashboard could not confirm availability. Nothing was started.") from exc
            # Keep the lock until the job/wake is committed. Never unlink the lock file.
            return method(remote, *args, **kwargs)
    return run


STARTER_HEARTBEAT_TTL = 10
STARTER_REQUEST_TTL = 8
STARTER_CONFIRM_TTL = 30


class Remote:
    def __init__(self, db, wake, clock=time.time, confirmation=None, revision_source=published_profile_revision, notification_store=None):
        self.db = sqlite3.connect(db)
        db_path = None if db == ":memory:" else Path(db).resolve()
        self.admission_lock = None if db_path is None else db_path.with_name(db_path.name + ".deploy-gate")
        self.wake = wake
        self.clock = clock
        self.confirmation = confirmation
        self.revision_source = revision_source
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS device (
            id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL,
            deadline REAL NOT NULL, seen REAL, ready INTEGER NOT NULL DEFAULT 0,
            enrolled INTEGER NOT NULL DEFAULT 0, allowed TEXT NOT NULL DEFAULT '[]');
          CREATE TABLE IF NOT EXISTS device_center (
            id INTEGER PRIMARY KEY CHECK(id=1), pairing TEXT NOT NULL, report TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS starter_center (
            id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL, version TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS device_starter (
            id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL,
            heartbeat REAL, ready INTEGER NOT NULL DEFAULT 0,
            request_id TEXT, requested REAL,
            state TEXT CHECK(state IN ('queued','claimed','canceled','observed')));
          CREATE TABLE IF NOT EXISTS device_starter_managed (
            id INTEGER PRIMARY KEY CHECK(id=1), pairing TEXT NOT NULL, digest TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS device_starter_retirement (
            id INTEGER PRIMARY KEY CHECK(id=1), pairing TEXT NOT NULL,
            digest TEXT NOT NULL, evidence TEXT NOT NULL);
          CREATE TRIGGER IF NOT EXISTS device_starter_managed_rotation_guard
            BEFORE INSERT ON device_starter WHEN EXISTS (
              SELECT 1 FROM device_starter_managed AS m JOIN device AS d ON d.id=m.id
              WHERE m.id=1 AND m.pairing=d.digest AND m.digest<>NEW.digest)
            BEGIN SELECT RAISE(ABORT, 'Managed Starter registration must be retired first'); END;
          CREATE TABLE IF NOT EXISTS job (
            id TEXT PRIMARY KEY, action TEXT NOT NULL, made REAL NOT NULL,
            state TEXT NOT NULL, expires REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS job_result_receipt (
            id TEXT PRIMARY KEY, pairing TEXT NOT NULL, envelope TEXT NOT NULL,
            retry_until REAL NOT NULL);
          CREATE TRIGGER IF NOT EXISTS job_result_receipt_deleted AFTER DELETE ON job
            BEGIN DELETE FROM job_result_receipt WHERE id=OLD.id; END;
          CREATE TABLE IF NOT EXISTS job_play (
            id TEXT PRIMARY KEY, profile TEXT, revision INTEGER);
          CREATE TABLE IF NOT EXISTS job_session_force (
            id TEXT PRIMARY KEY, close_id TEXT NOT NULL UNIQUE);
          CREATE TRIGGER IF NOT EXISTS prune_job_session_force AFTER DELETE ON job
            BEGIN DELETE FROM job_session_force WHERE id=OLD.id; END;
          CREATE TABLE IF NOT EXISTS job_do_all (
            id TEXT PRIMARY KEY, stage INTEGER NOT NULL DEFAULT 0,
            cancel INTEGER NOT NULL DEFAULT 0);
          CREATE TABLE IF NOT EXISTS job_do_all_reason (
            id TEXT PRIMARY KEY, reason TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS job_do_all_detail (
            id TEXT PRIMARY KEY, detail TEXT, steam TEXT);
          CREATE TABLE IF NOT EXISTS job_timing (
            id TEXT PRIMARY KEY, claimed REAL NOT NULL, recorded REAL,
            preflight_ms INTEGER, worker_ms INTEGER);
          CREATE TRIGGER IF NOT EXISTS prune_job_timing AFTER DELETE ON job
          FOR EACH ROW BEGIN DELETE FROM job_timing WHERE id=OLD.id; END;
          CREATE TABLE IF NOT EXISTS job_do_all_outcomes (
            id TEXT PRIMARY KEY, steps TEXT NOT NULL CHECK(steps IN ('0','1','2','3','4','5','6','7')));
          CREATE TRIGGER IF NOT EXISTS prune_job_do_all_outcomes AFTER DELETE ON job
            BEGIN DELETE FROM job_do_all_outcomes WHERE id=OLD.id; END;
          CREATE TABLE IF NOT EXISTS job_do_all_contact (
            id TEXT PRIMARY KEY, seen REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS owner_preferences (
            id INTEGER PRIMARY KEY CHECK(id=1), profile TEXT, pinned TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS device_about (
            id INTEGER PRIMARY KEY CHECK(id=1), build TEXT, release TEXT, paused INTEGER NOT NULL);
          CREATE TABLE IF NOT EXISTS device_play (
            id INTEGER PRIMARY KEY CHECK(id=1), allowed TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS device_play_hint (
            id INTEGER PRIMARY KEY CHECK(id=1), blocker TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS event (key TEXT PRIMARY KEY, value REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS used_form (id TEXT PRIMARY KEY, used REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS wake_check (
            id INTEGER PRIMARY KEY CHECK(id=1),
            requested_at REAL NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('checking','reachable','unconfirmed','not_configured')));
        """)
        # A previous process may have handed work to an agent. Never replay it.
        with self.db:
            self.db.execute("UPDATE job SET state='interrupted' WHERE state IN ('queued','claimed')")
            self.db.execute("DELETE FROM device_center")
            self.db.execute("UPDATE device SET ready=0")
            # Do not erase the distinction between a managed enrollment
            # that never received its reply and a used receiver. Preserve
            # only the exact pristine managed row; all used work is canceled.
            self.db.execute("UPDATE device_starter SET heartbeat=NULL,ready=0,state='canceled' "
                            "WHERE heartbeat IS NOT NULL OR ready<>0 OR request_id IS NOT NULL "
                            "OR requested IS NOT NULL OR state IS NOT NULL OR NOT EXISTS ("
                            "SELECT 1 FROM device_starter_managed AS m JOIN device AS d "
                            "ON d.id=m.id AND d.digest=m.pairing "
                            "WHERE m.id=device_starter.id AND m.digest=device_starter.digest)")
            self.db.execute("DELETE FROM device_play")
            self.db.execute("DELETE FROM device_play_hint")
            # A process restart cannot resume an in-memory probe.
            self.db.execute("UPDATE wake_check SET status='unconfirmed' WHERE status='checking'")
        # Notification state is only a projection. Never write a notification
        # row or trigger into the original job database/transaction.
        self.notification_store = notification_store
        self._notification_baseline()

    def cleanup(self):
        now = self.clock()
        with self.db:
            self.db.execute("UPDATE job SET state='expired' WHERE state='queued' AND expires<=?", (now,))
            self.db.execute("UPDATE job SET state='unknown_result' WHERE state='claimed' AND expires<=?", (now,))
            self.db.execute("DELETE FROM job WHERE id NOT IN (SELECT id FROM job ORDER BY made DESC LIMIT 30)")
            self.db.execute("DELETE FROM job_play WHERE id NOT IN (SELECT id FROM job)")
            self.db.execute("DELETE FROM job_do_all WHERE id NOT IN (SELECT id FROM job)")
            self.db.execute("DELETE FROM job_do_all_reason WHERE id NOT IN (SELECT id FROM job)")
            self.db.execute("DELETE FROM job_do_all_detail WHERE id NOT IN (SELECT id FROM job)")
            self.db.execute("DELETE FROM job_do_all_contact WHERE id NOT IN (SELECT id FROM job)")

    def _notification_baseline(self):
        self._notification_pairing = None
        self._notification_seen = set()
        if self.notification_store is None:
            return
        try:
            device = self.device()
            if device is not None:
                self._notification_pairing = device[0]
            self._notification_seen = {row[0] for row in self.db.execute("SELECT id FROM job")}
        except Exception:
            # Failure to identify history is not permission to send it.
            self.notification_store = None

    def drain_notifications(self):
        if self.notification_store is None:
            return
        # Best-effort postcommit observation only. Restart/enable/pair change
        # establishes a new baseline; unobserved outcomes may be missed at
        # restart, but old outcomes are never replayed. Existing Activity is
        # authoritative. No notification mutation occurs in the job DB.
        try:
            if self.db.execute("SELECT 1 FROM job WHERE state IN ('queued','claimed') AND expires<=? LIMIT 1",
                               (self.clock(),)).fetchone():
                self.cleanup()  # existing lease expiry transition only when due
            device = self.device()
            pairing = device[0] if device is not None else None
            if pairing != self._notification_pairing:
                self._notification_baseline()
                return
            if device is None or not device[4]:
                return
            rows = self.db.execute("SELECT id,action,state,made FROM job ORDER BY made DESC LIMIT 30").fetchall()
            self._notification_seen.intersection_update(row[0] for row in rows)
            for job_id, action, outcome, made in reversed(rows):
                if job_id in self._notification_seen or outcome in ("queued", "claimed"):
                    continue
                # Existing jobs have a bounded lease; suppress very old results
                # if the separate outbox stayed unavailable for a long time.
                message = notification_job_message(action, outcome)
                if message is not None and self.clock() - made <= 3600:
                    key = "job:" + hashlib.sha256((pairing + ":" + job_id).encode()).hexdigest()
                    self.notification_store.enqueue(key, *message, url="/?view=activity")
                self._notification_seen.add(job_id)
                return  # one bounded notification DB admission per tick
        except Exception:
            # Keep the event eligible for bounded retry; no action result is
            # changed, rolled back, acknowledged differently or re-executed.
            return

    def once(self, key):
        if not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", key):
            raise ValueError("Invalid form identifier.")
        with self.db:
            self.db.execute("DELETE FROM used_form WHERE used<?", (self.clock() - 86400,))
            if not self.db.execute("INSERT OR IGNORE INTO used_form VALUES(?,?)",
                                   (key, self.clock())).rowcount:
                raise ValueError("This form has already been used. Refresh the dashboard.")

    def pair(self):
        token = secrets.token_urlsafe(32)
        self.revoke()
        with self.db:
            self.db.execute("INSERT INTO device(id,digest,deadline) VALUES(1,?,?)",
                            (fingerprint(token), self.clock() + 600))
        self._notification_baseline()
        return token

    def revoke(self):
        if self.confirmation:
            self.confirmation.cancel()
        with self.db:
            self.db.execute("DELETE FROM device")
            self.db.execute("DELETE FROM device_center")
            self.db.execute("DELETE FROM starter_center")
            self.db.execute("DELETE FROM device_starter")
            self.db.execute("DELETE FROM device_starter_managed")
            self.db.execute("DELETE FROM device_starter_retirement")
            self.db.execute("DELETE FROM job_result_receipt")
            self.db.execute("DELETE FROM device_play")
            self.db.execute("DELETE FROM device_play_hint")
            self.db.execute("DELETE FROM device_about")
            self.db.execute("DELETE FROM event WHERE key='wake'")
            self.db.execute("DELETE FROM wake_check")
            self.db.execute("UPDATE job SET state='canceled' WHERE state='queued'")
            self.db.execute("UPDATE job SET state='unknown_result' WHERE state='claimed'")
        self._notification_baseline()

    def device(self):
        return self.db.execute("SELECT digest,deadline,seen,ready,enrolled,allowed FROM device").fetchone()

    def authorized(self, token, enrollment=False):
        device = self.device()
        return bool(device and bool(device[4]) != enrollment and device[1] > self.clock() and
                    re.fullmatch(r"[A-Za-z0-9_-]{43}", token) and
                    hmac.compare_digest(device[0], fingerprint(token)))

    def enroll(self):
        token = secrets.token_urlsafe(32)
        with self.db:
            self.db.execute("UPDATE device SET digest=?, deadline=?, enrolled=1 WHERE id=1 AND enrolled=0",
                            (fingerprint(token), self.clock() + 90 * 86400))
        self._notification_baseline()
        return token

    @staticmethod
    def starter_fingerprint(token, pairing_digest):
        # Invalidate the starter if an older dashboard version replaces the full pairing.
        # No full-agent plaintext secret is copied to the starter store.
        return fingerprint("cafe-starter-v1:" + pairing_digest + ":" + token)

    def starter_managed(self):
        return bool(self.db.execute("SELECT 1 FROM device_starter_managed AS m JOIN device AS d "
                                    "ON d.id=m.id AND d.digest=m.pairing WHERE m.id=1").fetchone())

    def _starter_registration_snapshot(self, now):
        # One database read binds registration and the current device identity
        # together. No heartbeat, challenge, registration or job state writes.
        try:
            return self.db.execute(
                "SELECT CASE WHEN typeof(d.enrolled)='integer' AND d.enrolled=1 "
                "AND typeof(d.deadline) IN ('integer','real') AND d.deadline>? AND d.deadline<253402300800 "
                "AND typeof(d.digest)='text' AND length(d.digest)=64 AND d.digest NOT GLOB '*[^a-f0-9]*' THEN "
                "CASE WHEN s.id IS NULL AND m.id IS NULL THEN 'Absent' "
                "WHEN s.id IS NOT NULL AND typeof(s.digest)='text' AND length(s.digest)=64 "
                "AND s.digest NOT GLOB '*[^a-f0-9]*' THEN "
                "CASE WHEN m.id IS NULL THEN 'Legacy' "
                "WHEN typeof(m.pairing)='text' AND typeof(m.digest)='text' "
                "AND m.pairing=d.digest AND m.digest=s.digest THEN 'Managed' "
                "ELSE 'Unknown' END ELSE 'Unknown' END ELSE 'Unknown' END, "
                "d.digest,d.deadline,d.enrolled "
                "FROM device AS d LEFT JOIN device_starter AS s ON s.id=d.id "
                "LEFT JOIN device_starter_managed AS m ON m.id=d.id WHERE d.id=1",
                (now,),
            ).fetchone()
        except sqlite3.Error:
            return None

    def starter_registration(self):
        # Owner-visible classification only. No pairing, receiver readiness
        # or operational authority is inferred from an unknown snapshot.
        row = self._starter_registration_snapshot(self.clock())
        return row[0] if row and row[0] in {"Absent", "Legacy", "Managed", "Unknown"} else "Unknown"

    def observe_starter_registration(self, token):
        # Same pairing fingerprint/authentication primitive as authorized(),
        # but use the very SELECT that classifies the Starter. An expired,
        # malformed or replaced pairing cannot authorize an Absent reply.
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            return None
        now = self.clock()
        if type(now) not in (int, float) or not 0 <= now < 253402300800:
            return None
        row = self._starter_registration_snapshot(now)
        if not row:
            return None
        registration, digest, deadline, enrolled = row
        if (type(digest) is not str or not re.fullmatch(r"[a-f0-9]{64}", digest)
                or not hmac.compare_digest(digest, fingerprint(token))
                or type(deadline) not in (int, float) or not now < deadline < 253402300800
                or type(enrolled) is not int or enrolled != 1):
            return None
        if registration not in {"Absent", "Legacy", "Managed", "Unknown"}:
            return None
        return registration, int(now)

    def _legacy_starter_retirement_record(self):
        # Read only, fixed legacy classification and current pairing.
        # A fresh receiver, active job, pending request or ambiguous record
        # must not be retired by this recovery action.
        if self.starter_registration() != "Legacy" or self.busy():
            return None
        row = self.db.execute(
            "SELECT d.digest,s.digest,s.heartbeat,s.ready,s.request_id,s.requested,s.state "
            "FROM device d JOIN device_starter s ON s.id=d.id "
            "WHERE d.id=1 AND NOT EXISTS (SELECT 1 FROM device_starter_managed WHERE id=1)"
        ).fetchone()
        if not row:
            return None
        pair, starter, heartbeat, ready, request_id, requested, state = row
        if (not isinstance(pair, str) or not re.fullmatch(r"[a-f0-9]{64}", pair)
                or not isinstance(starter, str) or not re.fullmatch(r"[a-f0-9]{64}", starter)
                or type(ready) is not int or ready not in (0, 1)):
            return None
        now = self.clock()
        for stamp in (heartbeat, requested):
            if stamp is not None and (type(stamp) not in (int, float)
                    or not math.isfinite(stamp) or not 0 <= stamp <= now):
                return None
        if heartbeat is not None and now - heartbeat <= STARTER_HEARTBEAT_TTL:
            return None
        if state is None:
            if request_id is not None or requested is not None:
                return None
        elif (state not in ("queued", "claimed", "canceled", "observed")
              or not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", request_id)
              or requested is None):
            return None
        if state in ("queued", "claimed") and now - requested <= STARTER_CONFIRM_TTL:
            return None
        return row

    @staticmethod
    def _legacy_starter_retirement_scope(record, form_id, minute):
        # The opaque MAC binds the exact old row, current pairing, distinct
        # operation and one-time form ID. Never expose underlying digests.
        payload = json.dumps(["legacy-starter-retirement-v1", form_id, minute, *record[1:]],
                             separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        return hmac.new(record[0].encode("ascii"), payload.encode("ascii"), hashlib.sha256).hexdigest()

    def legacy_starter_retirement_confirmation(self):
        try:
            record = self._legacy_starter_retirement_record()
            if record:
                form_id = secrets.token_urlsafe(24)
                return form_id, self._legacy_starter_retirement_scope(record, form_id, int(self.clock() // 60))
        except sqlite3.Error:
            pass
        return None

    @admitted
    def retire_legacy_starter(self, form_id, scope):
        if (not isinstance(form_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", form_id)
                or not isinstance(scope, str) or not re.fullmatch(r"[a-f0-9]{64}", scope)):
            raise ValueError("Invalid legacy Starter removal confirmation.")
        try:
            with self.db:
                # Recheck exact current pairing/row and blockers atomically
                # with consuming this one form and deleting only that row.
                self.db.execute("BEGIN IMMEDIATE")
                record = self._legacy_starter_retirement_record()
                minute = int(self.clock() // 60)
                if not record or not any(hmac.compare_digest(
                        scope, self._legacy_starter_retirement_scope(record, form_id, candidate))
                        for candidate in (minute, minute - 1)):
                    raise ValueError("Legacy Starter registration changed or is unavailable. Nothing was removed.")
                if not self.db.execute("INSERT OR IGNORE INTO used_form VALUES(?,?)",
                                       (form_id, self.clock())).rowcount:
                    raise ValueError("This removal confirmation has already been used.")
                if self.db.execute(
                        "DELETE FROM device_starter WHERE id=1 AND digest=? "
                        "AND NOT EXISTS (SELECT 1 FROM device_starter_managed WHERE id=1) "
                        "AND EXISTS (SELECT 1 FROM device WHERE id=1 AND digest=?)",
                        (record[1], record[0])).rowcount != 1:
                    raise ValueError("Legacy Starter registration changed. Nothing was removed.")
        except sqlite3.Error as exc:
            raise ValueError("Legacy Starter removal could not be verified. Check the registration before retrying.") from exc

    def enroll_starter(self, *, managed=False):
        # Local explicit opt-in is authenticated with the existing full-agent secret.
        # The resulting credential never passes the ordinary device endpoint gate.
        # Managed enrollment is create-only: even an old nonmanaged or
        # inconsistent registration must be retired through its own route.
        try:
            with self.db:
                if self.starter_managed():
                    return None
                if managed and (self.db.execute("SELECT 1 FROM device_starter WHERE id=1").fetchone()
                                or self.db.execute("SELECT 1 FROM device_starter_managed WHERE id=1").fetchone()):
                    return None
                token = secrets.token_urlsafe(32)
                pairing_digest = self.device()[0]
                digest = self.starter_fingerprint(token, pairing_digest)
                if managed:
                    self.db.execute("INSERT INTO device_starter(id,digest) VALUES(1,?)", (digest,))
                    self.db.execute("INSERT INTO device_starter_managed VALUES(1,?,?)", (pairing_digest, digest))
                else:
                    self.db.execute("INSERT OR REPLACE INTO device_starter(id,digest) VALUES(1,?)", (digest,))
        except sqlite3.IntegrityError:
            if managed:
                # A concurrent/inconsistent existing row must never be
                # replaced; the transaction rolls back both inserts.
                return None
            raise
        return token

    def retire_unclaimed_managed_starter(self):
        """Exactly the lost enrollment reply case; never retire a used receiver."""
        with self.db:
            if not self.starter_managed():
                return False
            row = self.db.execute(
                "SELECT heartbeat,request_id,requested,state FROM device_starter WHERE id=1"
            ).fetchone()
            if row != (None, None, None, None):
                return False
            self.db.execute("DELETE FROM device_starter_managed")
            self.db.execute("DELETE FROM device_starter")
            return True

    def active_starter_retirement_scope(self, token, evidence):
        # Both current pairing and exact scoped credential are needed.
        # The local receipt hash is only a correlation value, not remote
        # attestation of Windows file deletion.
        device = self.device()
        if (not device or not device[4] or device[1] <= self.clock()
                or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
                or not isinstance(evidence, str) or not re.fullmatch(r"[a-f0-9]{64}", evidence)):
            return None
        pairing = device[0]
        digest = self.starter_fingerprint(token, pairing)
        row = self.db.execute("SELECT d.digest,m.pairing,m.digest FROM device_starter AS d "
                              "LEFT JOIN device_starter_managed AS m ON m.id=d.id WHERE d.id=1").fetchone()
        if row:
            if row == (digest, pairing, digest):
                return ("active", pairing, digest, evidence)
            return None
        # A lost success response can be acknowledged only with the same
        # old scoped credential, full current pairing and exact evidence. No
        # fresh registration may be touched by retrying the retired scope.
        prior = self.db.execute("SELECT pairing,digest,evidence FROM device_starter_retirement WHERE id=1").fetchone()
        if prior == (pairing, digest, evidence) and not self.starter_managed():
            return ("retired", pairing, digest, evidence)
        return None

    def retire_active_managed_starter(self, token, evidence, expected_scope):
        with self.db:
            scope = self.active_starter_retirement_scope(token, evidence)
            if scope is None or scope != expected_scope:
                return None
            if scope[0] == "retired":
                return "already_retired"
            heartbeat, ready, requested, state = self.db.execute(
                "SELECT heartbeat,ready,requested,state FROM device_starter WHERE id=1").fetchone()
            now = self.clock()
            if ((ready and heartbeat is not None and 0 <= now - heartbeat <= STARTER_HEARTBEAT_TTL)
                    or (state == "queued" and requested is not None and 0 <= now - requested <= STARTER_REQUEST_TTL)
                    or (state == "claimed" and requested is not None and 0 <= now - requested <= STARTER_CONFIRM_TTL)):
                return "busy"
            self.db.execute("INSERT OR REPLACE INTO device_starter_retirement VALUES(1,?,?,?)", scope[1:])
            self.db.execute("DELETE FROM device_starter_managed")
            self.db.execute("DELETE FROM device_starter")
            return "retired"

    def starter_authorized(self, token):
        device = self.device()
        row = self.db.execute("SELECT digest FROM device_starter WHERE id=1").fetchone()
        return bool(device and device[4] and device[1] > self.clock() and row
                    and re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
                    and hmac.compare_digest(row[0], self.starter_fingerprint(token, device[0])))

    def revoke_starter(self):
        with self.db:
            self.db.execute("DELETE FROM device_starter_managed")
            self.db.execute("DELETE FROM device_starter")

    def full_agent_online(self):
        d = self.device()
        return bool(d and d[4] and d[1] > self.clock()
                    and d[2] is not None and 0 <= self.clock() - d[2] <= 15)

    def starter_status(self):
        now = self.clock()
        row = self.db.execute(
            "SELECT heartbeat,ready,requested,state FROM device_starter WHERE id=1"
        ).fetchone()
        if self.full_agent_online():
            return False, "Agent is online."
        d = self.device()
        if (not d or not d[4] or d[1] <= now or not row):
            return False, "On Windows, open Home PC Remote Control and choose Start agent."
        heartbeat, ready, requested, state = row
        fresh = heartbeat is not None and 0 <= now - heartbeat <= STARTER_HEARTBEAT_TTL
        recent = requested is not None and 0 <= now - requested <= STARTER_CONFIRM_TTL
        if recent and (state == "claimed" or
                       (state == "queued" and fresh and ready and now - requested <= STARTER_REQUEST_TTL)):
            return False, "Request sent. Waiting for the full Home Agent to check in."
        if self.busy() or not fresh or not ready:
            note = ("Start not confirmed. " if recent else "")
            return False, note + "The starter is unavailable. On Windows, choose Start agent in Home PC Remote Control."
        return True, ("Start not confirmed. You can retry." if recent else "Start the opted-in Home Agent.")

    @admitted
    def request_starter(self, *, center_scope=None, job_id=None):
        if center_scope is not None:
            if not self.valid_center_scope(center_scope) or not self.center_starter():
                raise ValueError("Wait for a fresh Managed Starter check-in for this pairing.")
        available, detail = self.starter_status()
        if not available:
            raise ValueError(detail)
        if job_id is not None:
            self.once(job_id)
        with self.db:
            self.db.execute(
                "UPDATE device_starter SET request_id=?,requested=?,state='queued' WHERE id=1",
                (secrets.token_urlsafe(32), self.clock()),
            )

    def starter_poll(self, ready, version=None):
        now = self.clock()
        row = self.db.execute(
            "SELECT heartbeat,ready,request_id,requested,state FROM device_starter WHERE id=1"
        ).fetchone()
        old_heartbeat, old_ready, request_id, requested, state = row
        warm = old_ready and old_heartbeat is not None and 0 <= now - old_heartbeat <= STARTER_HEARTBEAT_TTL
        blocked = not ready or self.full_agent_online() or self.busy()
        delivery = None
        with self.db:
            self.db.execute("UPDATE device_starter SET heartbeat=?,ready=? WHERE id=1",
                            (now, ready and not blocked))
            if version and self.starter_managed():
                self.db.execute("INSERT OR REPLACE INTO starter_center SELECT id,digest,? FROM device_starter",
                                (version,))
            else:
                self.db.execute("DELETE FROM starter_center")
            if state == "queued":
                if not warm or blocked or requested is None or not 0 <= now - requested <= STARTER_REQUEST_TTL:
                    self.db.execute("UPDATE device_starter SET state='canceled' WHERE id=1")
                else:
                    self.db.execute("UPDATE device_starter SET state='claimed' WHERE id=1")
                    delivery = request_id
        return delivery

    def allowed_actions(self):
        device = self.device()
        return json.loads(device[5]) if device else []

    def agent_about(self):
        row = self.db.execute("SELECT build,release,paused FROM device_about WHERE id=1").fetchone()
        return row if row else (None, None, False)

    def allowed_play(self):
        row = self.db.execute("SELECT allowed FROM device_play WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None

    def play_hint(self):
        row = self.db.execute("SELECT blocker FROM device_play_hint WHERE id=1").fetchone()
        return row[0] if row else None

    def preferences(self):
        row = self.db.execute("SELECT profile,pinned FROM owner_preferences WHERE id=1").fetchone()
        # Ignore retired shortcuts without resetting the user's other pins or profile.
        return (row[0], tuple(pin for pin in json.loads(row[1]) if pin in PINNABLE)) if row else (None, DEFAULT_PINS)

    def save_preferences(self, profile, pins):
        if ((profile is not None and profile not in PLAY_PROFILES) or len(pins) > 3
                or len(set(pins)) != len(pins) or any(pin not in PINNABLE for pin in pins)):
            raise ValueError("Choose a valid default profile and up to three distinct shortcuts.")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO owner_preferences VALUES(1,?,?)",
                            (profile, json.dumps(pins)))

    def busy(self):
        return bool(self.db.execute("SELECT 1 FROM job WHERE state IN ('queued','claimed') AND expires>?",
                                    (self.clock(),)).fetchone())

    def _record_wake_probe(self, state, ended=False):
        if state == "reachable":
            outcome = "reachable"
        elif state == "unconfirmed" or ended:
            outcome = "unconfirmed"
        else:
            return
        self.db.execute("UPDATE wake_check SET status=? WHERE id=1 AND status='checking'", (outcome,))

    def last_wake(self):
        # Read only the latest summary, associated with the same successful wake.
        # The join also hides stale history if an older version replaced or cleared that event.
        row = self.db.execute(
            "SELECT requested_at, status FROM wake_check "
            "JOIN event ON event.key='wake' AND event.value=wake_check.requested_at WHERE id=1"
        ).fetchone()
        return {"at": int(row[0]), "status": row[1]} if row else None

    def status(self):
        d = self.device()
        now = self.clock()
        if not d or d[1] <= now:
            return "Not paired"
        if d[2] is None:
            return "Waiting for first pairing"
        if now - d[2] <= 15:
            return "Cafe ready" if d[3] else "Agent not ready"
        wake = self.db.execute("SELECT value FROM event WHERE key='wake'").fetchone()
        if not wake or now - wake[0] >= 120 or d[2] >= wake[0]:
            return "Offline or signed out"
        if self.confirmation:
            state = self.confirmation.state
            if state in ("reachable", "unconfirmed"):
                with self.db:
                    self._record_wake_probe(state)
            return {
                "checking": WAKE_CHECKING,
                "reachable": WAKE_REACHABLE,
                "unconfirmed": WAKE_UNCONFIRMED,
            }.get(state, WAITING_FOR_CHECKIN)
        return WAITING_FOR_CHECKIN

    @admitted
    def mark_wake(self, request_id=None):
        if request_id is not None:
            self.once(request_id)
        d = self.device()
        if not d or d[2] is None or d[1] <= self.clock():
            raise ValueError("Pair the Windows PC before using power-on.")
        status = self.status()
        if status == "Cafe ready":
            raise ValueError("The PC is already ready.")
        if self.busy():
            raise ValueError("Wait for the pending action.")
        if status in (WAKE_CHECKING, WAKE_REACHABLE):
            raise ValueError("Power-on already requested; waiting for the Windows agent.")
        previous = self.db.execute("SELECT value FROM event WHERE key='wake'").fetchone()
        if previous and self.clock() - previous[0] < 20:
            raise ValueError("Power-on already requested; wait before retrying.")
        self.wake()
        requested_at = self.clock()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO event VALUES('wake',?)", (requested_at,))
            self.db.execute(
                "INSERT OR REPLACE INTO wake_check VALUES(1, ?, ?)",
                (requested_at, "checking" if self.confirmation else "not_configured"),
            )
        if self.confirmation:
            self.confirmation.start()

    @admitted
    def queue(self, action, job_id):
        self.cleanup()
        if action not in ACTIONS or not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", job_id):
            raise ValueError("Invalid action request.")
        existing = self.db.execute("SELECT action FROM job WHERE id=?", (job_id,)).fetchone()
        if existing:
            if existing[0] != action:
                raise ValueError("Request already used.")
            return
        if self.status() != "Cafe ready":
            raise ValueError("The Windows agent is not ready. Nothing was queued.")
        if action not in self.allowed_actions():
            raise ValueError("This action is not enabled on the Windows PC.")
        if self.db.execute("SELECT 1 FROM job WHERE state IN ('queued','claimed')").fetchone():
            raise ValueError("Wait for the pending action.")
        with self.db:
            self.db.execute("INSERT INTO job VALUES(?,?,?,'queued',?)",
                            (job_id, action, self.clock(), self.clock() + 12))

    @admitted
    def queue_play(self, action, job_id, profile=None):
        self.cleanup()
        if action not in PLAY_ENABLED or not PLAY_JOB_ID.fullmatch(job_id):
            raise ValueError("Invalid or unavailable Play action.")
        if action == "rdyrepeek":
            if profile is not None:
                raise ValueError("rdyrepeek does not use a profile.")
        elif profile not in PLAY_PROFILES:
            raise ValueError("Choose an available CafeLauncher profile.")
        existing = self.db.execute(
            "SELECT j.action,p.id,p.profile FROM job j LEFT JOIN job_play p ON p.id=j.id WHERE j.id=?",
            (job_id,),
        ).fetchone()
        if existing is not None:
            if existing != (action, job_id, profile):
                raise ValueError("Request already used.")
            return
        if self.status() != "Cafe ready":
            raise ValueError("The Windows agent is not ready. Nothing was queued.")
        device = self.device()
        if device is None or device[2] is None or not 0 <= self.clock() - device[2] <= 15:
            raise ValueError("Wait for a fresh Home Agent check-in.")
        allowed = set(self.allowed_play() or ())
        if action not in allowed or (action == "do-all" and not DO_ALL_REQUIRED <= allowed):
            raise ValueError(play_blocker_text(action, self.play_hint()))
        if self.busy():
            raise ValueError("Wait for the pending action.")
        revision = self.revision_source(profile) if profile is not None else None
        if profile is not None and (type(revision) is not int or not 0 < revision <= (1 << 63) - 1):
            raise ValueError("Published profile revision is unavailable.")
        now = self.clock()
        with self.db:
            self.db.execute("DELETE FROM used_form WHERE used<?", (now - 86400,))
            if not self.db.execute("INSERT OR IGNORE INTO used_form VALUES(?,?)", (job_id, now)).rowcount:
                raise ValueError("This form has already been used. Refresh the dashboard.")
            self.db.execute("INSERT INTO job VALUES(?,?,?,'queued',?)", (job_id, action, now, now + 12))
            self.db.execute("INSERT INTO job_play VALUES(?,?,?)", (job_id, profile, revision))
            if action == "do-all":
                self.db.execute("INSERT INTO job_do_all(id) VALUES(?)", (job_id,))

    def session_force_candidate(self, *, submitted=None):
        # Source is a receipt from the latest normal close on this pairing.
        # No process name, PID, or executable path crosses the network.
        device = self.device()
        if not device:
            return None
        row = self.db.execute(
            "SELECT j.id,r.pairing,t.recorded,j.state FROM job j "
            "LEFT JOIN job_result_receipt r ON r.id=j.id LEFT JOIN job_timing t ON t.id=j.id "
            "WHERE j.action='close-cs2' ORDER BY j.made DESC,j.rowid DESC LIMIT 1"
        ).fetchone()
        if (row is None or row[3] != "cs2_close_unconfirmed" or row[1] != device[0]
                or row[2] is None or not 0 <= self.clock() - row[2] < SESSION_FORCE_SECONDS):
            return None
        used = self.db.execute("SELECT id FROM job_session_force WHERE close_id=?", (row[0],)).fetchone()
        return row[0] if not used or used[0] == submitted else None

    @admitted
    def queue_session(self, action, job_id, close_id=None, *, confirmation=None):
        self.cleanup()
        if action not in SESSION_ACTIONS or not PLAY_JOB_ID.fullmatch(job_id):
            raise ValueError("Invalid session action.")
        if action == "end-cs2":
            if not close_id or not PLAY_JOB_ID.fullmatch(close_id):
                raise ValueError("Confirm the specific CS2 task first.")
        elif close_id is not None:
            raise ValueError("Unexpected task confirmation.")

        if action == "shutdown-pc":
            if not self.valid_shutdown_confirmation(confirmation):
                raise ValueError("Open a fresh confirmation and explicitly confirm the normal shutdown.")
        elif confirmation is not None:
            raise ValueError("Unexpected shutdown confirmation.")

        prior = self.db.execute("SELECT j.action,f.close_id FROM job j "
                                "LEFT JOIN job_session_force f ON f.id=j.id WHERE j.id=?", (job_id,)).fetchone()
        if prior:
            if prior != (action, close_id):
                raise ValueError("Request already used.")
            return
        if self.status() != "Cafe ready":
            raise ValueError("The Windows agent is not ready. Nothing was queued.")
        seen = self.device()[2]
        if seen is None or not 0 <= self.clock() - seen <= 15:
            raise ValueError("Wait for a fresh Home Agent check-in.")
        allowed = set(self.allowed_play() or ())
        if action not in allowed or (action == "end-cs2" and "close-cs2" not in allowed):
            if action == "shutdown-pc":
                raise ValueError("Update the Home Agent, allow shutdown in Home PC Remote Control, unlock Windows and close CS2.")
            raise ValueError("Unlock Windows and allow this action in Home PC Remote Control.")
        if self.busy():
            raise ValueError("Wait for the pending action.")
        if action == "end-cs2" and self.session_force_candidate() != close_id:
            raise ValueError("This confirmation is no longer valid. Check CS2 on Windows or try Close CS2 first.")
        now = self.clock()
        if action == "shutdown-pc" and self.recent_shutdown():
            raise ValueError("A shutdown was recently requested. Check the PC before making another request.")
        if action == "close-cs2" and self.db.execute(
            "SELECT 1 FROM job WHERE action='close-cs2' AND made>? LIMIT 1", (now - SESSION_CLOSE_COOLDOWN,)
        ).fetchone():
            raise ValueError("A close was just requested. Check its result before trying again.")
        with self.db:
            self.db.execute("DELETE FROM used_form WHERE used<?", (now - 86400,))
            if not self.db.execute("INSERT OR IGNORE INTO used_form VALUES(?,?)", (job_id, now)).rowcount:
                raise ValueError("This form has already been used. Refresh the dashboard.")
            self.db.execute("INSERT INTO job VALUES(?,?,?,'queued',?)", (job_id, action, now, now + 12))
            if action == "end-cs2":
                self.db.execute("INSERT INTO job_session_force VALUES(?,?)", (job_id, close_id))
            elif action == "shutdown-pc":
                self.db.execute("INSERT OR REPLACE INTO event VALUES('shutdown',?)", (now,))

    def center_report(self):
        if not self.full_agent_online():
            return {}
        row = self.db.execute(
            "SELECT report FROM device_center c JOIN device d ON d.id=c.id AND d.digest=c.pairing"
        ).fetchone()
        return json.loads(row[0]) if row else {}

    def center_starter(self):
        if not self.starter_managed():
            return None
        row = self.db.execute(
            "SELECT s.heartbeat,c.version FROM device_starter s "
            "JOIN device d ON d.id=s.id LEFT JOIN starter_center c ON c.id=s.id AND c.digest=s.digest "
            "WHERE s.id=1 AND d.enrolled=1 AND d.deadline>?", (self.clock(),)
        ).fetchone()
        if row and row[0] is not None and 0 <= self.clock() - row[0] <= STARTER_HEARTBEAT_TTL:
            return row[1], row[0]
        return None

    def center_start_status(self):
        if not self.starter_managed():
            return ""
        row = self.db.execute("SELECT requested,state FROM device_starter WHERE id=1").fetchone()
        if not row or row[0] is None or not 0 <= self.clock() - row[0] <= 300:
            return ""
        requested, state = row
        if ((state == "queued" and self.clock() - requested > STARTER_REQUEST_TTL)
                or (state == "claimed" and self.clock() - requested > STARTER_CONFIRM_TTL)):
            state = "canceled"
        return CENTER_START_STATES.get(state, "")

    def center_scope(self, minute=None):
        device = self.device()
        if not device or not device[4] or device[1] <= self.clock():
            return ""
        minute = int(self.clock() // 60) if minute is None else minute
        return hmac.new(device[0].encode("ascii"),
                        f"cafe-control-center-v1:{minute}".encode("ascii"), hashlib.sha256).hexdigest()

    def valid_center_scope(self, scope):
        minute = int(self.clock() // 60)
        return bool(re.fullmatch(r"[a-f0-9]{64}", scope) and any(
            hmac.compare_digest(scope, self.center_scope(candidate)) for candidate in (minute, minute - 1)
        ))

    @admitted
    def queue_center(self, action, job_id, scope):
        self.cleanup()
        if not self.valid_center_scope(scope):
            raise ValueError("Refresh Control Center to use the current pairing.")
        if action == "start-agent":
            raise ValueError("Use the scoped Starter request.")
        if action not in CENTER_ACTIONS or action not in self.center_report().get("allowed", ()):
            raise ValueError("This action needs a fresh, eligible Home Agent and permission on Windows.")
        if self.busy():
            raise ValueError("Wait for the pending action.")
        self.once(job_id)
        now = self.clock()
        with self.db:
            self.db.execute("INSERT INTO job VALUES(?,?,?,'queued',?)", (job_id, action, now, now + 12))

    def record_center_poll(self, center, ready, paused):
        # Called inside the normal poll transaction, with current pairing already authenticated.
        self.db.execute("DELETE FROM device_center")
        if center is None:
            return
        center = dict(center)
        receipt = center.pop("receipt")
        self.db.execute("INSERT INTO device_center SELECT id,digest,? FROM device", (json.dumps(center),))
        if receipt is None:
            return
        row = self.db.execute("SELECT action FROM job WHERE id=? AND state='claimed' AND expires>?",
                              (receipt["id"], self.clock())).fetchone()
        if row is None or row[0] not in CENTER_ACTIONS:
            return
        action, result = row[0], receipt["result"]
        if result == "center_confirmed" and not (
            (action == "pause-agent" and paused and not ready)
            or (action in {"resume-agent", "restart-agent"} and ready and not paused)
        ):
            return
        if result in {"center_checked", "center_failed"} and action != "check-updates":
            return
        self.db.execute("UPDATE job SET state=? WHERE id=?", (result, receipt["id"]))

    def shutdown_confirmation(self, minute=None):
        # Bind the checked confirmation to the current pairing, with a bounded
        # lifetime. An old controller page cannot confirm a newly paired PC.
        device = self.device()
        if not device or not device[4]:
            return ""
        minute = int(self.clock() // 60) if minute is None else minute
        mac = hmac.new(device[0].encode("ascii"),
                       f"cafe-shutdown-confirmation-v1:{minute}".encode("ascii"), hashlib.sha256).hexdigest()
        return f"{minute}.{mac}"

    def valid_shutdown_confirmation(self, confirmation):
        if not isinstance(confirmation, str) or not re.fullmatch(r"[0-9]{1,16}\.[0-9a-f]{64}", confirmation):
            return False
        minute = int(self.clock() // 60)
        return any(hmac.compare_digest(confirmation, self.shutdown_confirmation(candidate))
                   for candidate in (minute, minute - 1))

    def recent_shutdown(self):
        request = self.db.execute("SELECT value FROM event WHERE key='shutdown'").fetchone()
        return bool(request and self.clock() - request[0] < SHUTDOWN_COOLDOWN)

    def poll(self, ready, allowed, *, v2=False, about=(None, None, False), play_hint=None, center=None):
        self.cleanup()
        with self.db:
            if self.confirmation:
                # Snapshot a completed peer reply before cancellation makes it unavailable.
                self.confirmation.cancel(lambda state: self._record_wake_probe(state, ended=True))
            basic = [action for action in allowed if action in ACTIONS]
            self.db.execute("UPDATE device SET seen=?,ready=?,deadline=?,allowed=? WHERE id=1",
                            (self.clock(), ready, self.clock() + 90 * 86400, json.dumps(basic)))
            self.db.execute("UPDATE device_starter SET ready=0,state=CASE "
                            "WHEN state='claimed' AND ? AND requested BETWEEN ? AND ? THEN 'observed' "
                            "WHEN state='queued' THEN 'canceled' ELSE state END "
                            "WHERE ready=1 OR state IN ('queued','claimed')",
                            (ready, self.clock() - STARTER_CONFIRM_TTL, self.clock()))
            build, release, paused = about
            if build or (paused and not ready):
                self.db.execute("INSERT OR REPLACE INTO device_about VALUES(1,?,?,?)",
                                (build, release, paused and not ready))
            else:
                self.db.execute("DELETE FROM device_about")
            if v2:
                play = [action for action in allowed if action in PLAY_ENABLED or action in SESSION_ACTIONS]
                if "do-all" in play and not DO_ALL_REQUIRED <= set(play):
                    play.remove("do-all")
                self.db.execute("INSERT OR REPLACE INTO device_play VALUES(1,?)", (json.dumps(play),))
            else:
                self.db.execute("DELETE FROM device_play")
            if v2 and play_hint in PLAY_HINTS:
                self.db.execute("INSERT INTO device_play_hint VALUES(1,?) "
                                "ON CONFLICT(id) DO UPDATE SET blocker=excluded.blocker "
                                "WHERE blocker<>excluded.blocker", (play_hint,))
            else:
                self.db.execute("DELETE FROM device_play_hint")
            self.record_center_poll(center, ready, paused)
            queued = self.db.execute("SELECT id,action FROM job WHERE state='queued' LIMIT 1").fetchone()
            if queued and queued[1] in CENTER_ACTIONS:
                job_id, action = queued
                eligible = paused and not ready if action == "resume-agent" else ready and not paused
                if not eligible or not center or action not in center["allowed"]:
                    self.db.execute("UPDATE job SET state='center_deferred' WHERE id=?", (job_id,))
                    return None
                claimed = self.clock()
                lease = 120 if action == "check-updates" else 45
                self.db.execute("UPDATE job SET state='claimed',expires=? WHERE id=?", (claimed + lease, job_id))
                self.db.execute("INSERT INTO job_timing(id,claimed) VALUES(?,?)", (job_id, claimed))
                return {"id": job_id, "action": action}
            if not ready:
                self.db.execute("UPDATE job SET state='canceled' WHERE state='queued'")
                return None
            job = self.db.execute(
                "SELECT j.id,j.action,p.id,p.profile,p.revision FROM job j LEFT JOIN job_play p ON p.id=j.id "
                "WHERE j.state='queued' LIMIT 1"
            ).fetchone()
            if not job:
                return None
            job_id, action, context_id, profile, revision = job
            advanced = action in PLAY_ACTIONS
            session = action in SESSION_ACTIONS
            close_id = None
            if action == "end-cs2":
                source = self.db.execute("SELECT close_id FROM job_session_force WHERE id=?", (job_id,)).fetchone()
                close_id = source[0] if source else None
            if (action not in allowed
                    or (advanced and (not v2 or context_id is None or action not in PLAY_ENABLED))
                    or (session and not v2)
                    or (action == "end-cs2" and ("close-cs2" not in allowed or not close_id
                                                or self.session_force_candidate(submitted=job_id) != close_id))
                    or (not advanced and not session and action not in ACTIONS)):
                self.db.execute("UPDATE job SET state='canceled' WHERE id=?", (job_id,))
                return None
            lease = PLAY_CLAIM_TTL.get(action, 180) if advanced else 60
            claimed = self.clock()
            self.db.execute("UPDATE job SET state='claimed',expires=? WHERE id=?",
                            (claimed + lease, job_id))
            self.db.execute("INSERT INTO job_timing(id,claimed) VALUES(?,?)", (job_id, claimed))
            payload = {"id": job_id, "action": action}
            if v2:
                payload.update(profile=profile, revision=revision)
                if close_id is not None:
                    payload["close_id"] = close_id
            return payload

    def do_all_progress(self, job_id, stage, detail=None):
        if not PLAY_JOB_ID.fullmatch(job_id) or type(stage) is not int or not 0 <= stage < len(DO_ALL_STAGES):
            raise ValueError("Invalid Do All progress.")
        if detail is not None and (not isinstance(detail, str) or detail not in DO_ALL_DETAILS
                                   or DO_ALL_DETAILS[detail][0] != stage):
            raise ValueError("Invalid Do All progress detail.")
        self.cleanup()
        row = self.db.execute(
            "SELECT d.cancel,d.stage,t.detail,t.steam FROM job_do_all d JOIN job j ON j.id=d.id "
            "LEFT JOIN job_do_all_detail t ON t.id=j.id WHERE j.id=? AND j.state='claimed'",
            (job_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Do All job is no longer active.")
        with self.db:
            self.db.execute("UPDATE job_do_all SET stage=MAX(stage,?) WHERE id=?", (stage, job_id))
            # Contact for this claimed job only. Do not refresh the device's
            # readiness, capabilities, pairing deadline, or job expiry.
            self.db.execute("INSERT OR REPLACE INTO job_do_all_contact VALUES(?,?)",
                            (job_id, self.clock()))
            if stage >= row[1]:
                previous_detail = row[2] if stage == row[1] else None
                steam = row[3]
                # A generic later tick cannot erase a confirmed earlier Steam fact.
                if detail in STEAM_FACTS:
                    if detail == "steam_ready_after_launch":
                        steam = detail
                    elif detail == "steam_ready" and steam == "steam_started":
                        steam = "steam_ready_after_launch"
                    elif steam not in ("steam_started", "steam_ready_after_launch"):
                        steam = detail
                self.db.execute("INSERT OR REPLACE INTO job_do_all_detail VALUES(?,?,?)",
                                (job_id, detail or previous_detail, steam))
        return bool(row[0])

    def stop_do_all(self, job_id):
        if not PLAY_JOB_ID.fullmatch(job_id):
            raise ValueError("Invalid Do All job.")
        self.cleanup()
        with self.db:
            self.db.execute("UPDATE job SET state='canceled' WHERE id=? AND action='do-all' AND state='queued'", (job_id,))
            self.db.execute(
                "UPDATE job_do_all SET cancel=1 WHERE id=? AND EXISTS "
                "(SELECT 1 FROM job WHERE id=? AND state='claimed')", (job_id, job_id)
            )

    def active_do_all(self):
        return self.db.execute(
            "SELECT d.id,d.stage,d.cancel FROM job_do_all d JOIN job j ON j.id=d.id "
            "WHERE j.state IN ('queued','claimed') AND j.expires>? LIMIT 1", (self.clock(),),
        ).fetchone()

    def dashboard_active_job(self):
        row = self.db.execute(
            "SELECT j.id,j.action,j.state,p.profile,d.stage,d.cancel,t.detail,c.seen FROM job j "
            "LEFT JOIN job_play p ON p.id=j.id LEFT JOIN job_do_all d ON d.id=j.id "
            "LEFT JOIN job_do_all_detail t ON t.id=j.id LEFT JOIN job_do_all_contact c ON c.id=j.id "
            "WHERE j.state IN ('queued','claimed') AND j.expires>? ORDER BY j.made LIMIT 1",
            (self.clock(),),
        ).fetchone()
        return row

    def record_result_timing(self, job_id, timing):
        # Called only on first commit, in the same transaction as the result.
        details = timing or {}
        self.db.execute("UPDATE job_timing SET recorded=?,preflight_ms=?,worker_ms=? WHERE id=?",
                        (self.clock(), details.get("preflight_ms"), details.get("worker_ms"), job_id))

    def result(self, job_id, result, *, v2=False, reason=None, steps=None, timing=None):
        self.cleanup()
        now = self.clock()
        row = self.db.execute("SELECT action,state,expires FROM job WHERE id=?", (job_id,)).fetchone()
        device = self.device()
        if row is None or device is None or not device[4] or device[1] <= now:
            raise ValueError("Request is no longer active.")
        action = row[0]
        advanced = action in PLAY_ACTIONS
        session = action in SESSION_ACTIONS
        if action in CENTER_ACTIONS:
            raise ValueError("Control Center results require a fresh check-in.")
        valid_results = SESSION_RESULTS[action] if session else PLAY_RESULTS if advanced else RESULTS
        if (((advanced or session) and not v2) or result not in valid_results):
            raise ValueError("Invalid result.")
        if reason is not None and (not v2 or row[0] != "do-all" or
                                   not isinstance(reason, str) or reason not in DO_ALL_REASONS):
            raise ValueError("Invalid Do All result reason.")
        if steps is not None and (not v2 or row[0] != "do-all" or
                                  not isinstance(steps, str) or not re.fullmatch(r"[0-7]", steps)):
            raise ValueError("Invalid Do All step evidence.")
        if reason in STEAM_BLOCKERS:
            expected = {"steam_launch_unconfirmed": "interrupted", "steam_cs2_running": "blocked_cs2"}
            if steps not in (None, "0") or result != expected.get(reason, "skipped"):
                raise ValueError("Invalid Steam blocker evidence.")

        # The route and all accepted outcome fields must match. A replay only
        # acknowledges an existing receipt; it never updates a job, lease, or
        # diagnostic. A new pairing cannot acknowledge an earlier result.
        envelope = json.dumps([v2, result, reason, steps, timing], separators=(",", ":"), sort_keys=True)
        with self.db:
            receipt = self.db.execute(
                "SELECT pairing,envelope,retry_until FROM job_result_receipt WHERE id=?", (job_id,)
            ).fetchone()
            if receipt is not None:
                if (receipt[2] > now and hmac.compare_digest(receipt[0], device[0]) and
                        receipt[1] == envelope):
                    return
                raise ValueError("Request is no longer active.")
            if row[1] != "claimed" or row[2] <= now:
                raise ValueError("Request is no longer active.")
            if not self.db.execute("UPDATE job SET state=? WHERE id=? AND state='claimed' AND expires>?",
                                   (result, job_id, now)).rowcount:
                raise ValueError("Request is no longer active.")
            self.record_result_timing(job_id, timing)
            if reason is not None:
                self.db.execute("INSERT INTO job_do_all_reason VALUES(?, ?)", (job_id, reason))
            if steps is not None:
                self.db.execute("INSERT INTO job_do_all_outcomes VALUES(?, ?)", (job_id, steps))
            self.db.execute("INSERT INTO job_result_receipt VALUES(?,?,?,?)",
                            (job_id, device[0], envelope, now + 60))



# Kept in this module so the existing dashboard-only updater stages and rolls
# back the preview together with the owner gate. The prototype remains separate.
PREVIEW_STYLE = """
:root{color-scheme:dark;--bg:#111310;--panel:#1a1d18;--border:#333a30;--ink:#f0f4e9;--muted:#aeb6a6;--accent:#c9f47d;font:16px system-ui,sans-serif}
.sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
*{box-sizing:border-box}body{background:var(--bg);color:var(--ink);margin:0}a{color:var(--accent);text-underline-offset:.2em}
.shell{max-width:1500px;min-height:100vh;margin:auto;display:grid;grid-template-columns:190px minmax(0,1fr) 275px;gap:24px;padding:24px}
.sidebar,.rail{position:sticky;top:24px;align-self:start;min-width:0}.sidebar{display:grid;gap:12px}.sidebar strong{font-size:20px}
main{min-width:0}h1,h2,p,dl,dd{margin:0}h1{font-size:clamp(29px,4vw,42px);letter-spacing:-.04em;margin:13px 0 4px}h2{font-size:18px}
.muted,dt{color:var(--muted);font-size:13px}.eyebrow{font-size:11px;font-weight:750;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}time{white-space:nowrap}
.top,.links{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}.links{justify-content:flex-start}
.links a,.sidebar a,.mobile-nav a{display:inline-flex;align-items:center;min-height:44px;padding:0 10px;border:1px solid var(--border);border-radius:10px}
a[aria-current="page"]{background:#283223}.hero,.card{padding:17px;border:1px solid var(--border);border-radius:18px;background:var(--panel);min-width:0}
.hero{background:linear-gradient(110deg,#252d1f,#171b15);margin:18px 0 12px}.hero p{margin-top:8px}.hero h2{font-size:25px}
#home-power{margin-bottom:12px}.pc-ready{display:inline-flex;align-items:center;min-height:44px;color:var(--accent);font-weight:680}
#home-metrics{margin-top:14px}.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-bottom:16px}
#control-center .metrics{grid-template-columns:repeat(2,minmax(0,1fr));margin-top:14px}
#control-center dt{color:var(--ink);font-size:16px;font-weight:700}
#control-center dd{font-size:13px;font-weight:400}
#control-center .actions{margin-bottom:8px}
dd{margin:7px 0 4px;font-weight:680;overflow-wrap:anywhere}.time-note{color:var(--muted);font-size:12px;margin-top:6px}
.section+.section{margin-top:16px}.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
button{font:inherit;min-height:44px;border:1px solid #465140;border-radius:10px;padding:8px 11px}button:disabled{color:#a4ad9e;background:#232820}
.actions form{margin:0}.inline-control{min-width:0}.inline-status{font-size:13px;color:var(--ink);margin-top:5px;max-width:34ch;overflow-wrap:anywhere}.inline-status:empty{margin:0}select{font:inherit;max-width:100%;margin-left:.6rem;padding:.45rem;background:var(--panel);color:var(--ink);border:1px solid var(--border);border-radius:8px}.actions button:not(:disabled){border-color:#718858;color:var(--ink);background:#293921;cursor:pointer}
.actions button:not(:disabled):hover{background:#3b502c}.actions .power-button:not(:disabled){background:var(--accent);color:#1d2912}
.notice{padding:12px;border:1px solid #a0784e;border-radius:12px;background:#30271b;margin:12px 0}
.jobs{list-style:none;margin:10px 0 0;padding:0}.jobs li{padding:10px 0;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px}
.jobs li+li{border-top:1px solid var(--border)}.job-state{font-size:13px;font-weight:680}.agent-title{margin-bottom:12px}.rail dt:not(:first-child){margin-top:12px}.mobile-nav{display:none}
details summary{cursor:pointer;font-weight:700;padding:8px 0}
.job-live{border-color:#627449;margin:10px 0 16px}.job-live h2{margin:5px 0}.job-live .job-phase{font-weight:700;color:var(--accent);margin:6px 0}
.job-live form{margin-top:8px}.job-live button,.preferences button{background:#293921;color:var(--ink);cursor:pointer}
.job-steps{display:flex;flex-wrap:wrap;gap:6px;list-style:none;padding:0;margin:10px 0 0}.job-steps li{border:1px solid var(--border);border-radius:7px;padding:4px 8px;font-size:12px;color:var(--muted)}
.job-steps li[aria-current]{color:var(--accent);border-color:#718858}.jobs>li{display:block}.job-row{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.job-summary{margin-top:6px;line-height:1.42}.jobs details{font-size:12px;color:var(--muted)}.jobs details ul{padding-left:16px;margin:0}
.control-why{font-size:12px;color:var(--muted);margin-top:5px;max-width:48ch}.quick-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,165px),1fr))}
.quick-grid button{width:100%;text-align:left}.more-controls{margin-top:10px}.preferences{display:grid;grid-template-columns:minmax(95px,auto) minmax(0,1fr);gap:8px;align-items:center;margin-top:12px}
.preferences select{margin:0}.preferences button{grid-column:1/-1;justify-self:start}
footer{font-size:12px;color:var(--muted);padding-top:16px}
@media(max-width:1100px){.shell{grid-template-columns:155px minmax(0,1fr);max-width:970px}.rail{display:none}}
@media(max-width:610px){.shell{display:block;padding:15px 15px calc(80px + env(safe-area-inset-bottom))}.sidebar{display:none}.mobile-nav{display:flex;position:fixed;z-index:2;bottom:0;left:0;right:0;justify-content:space-around;gap:4px;padding:6px 6px calc(6px + env(safe-area-inset-bottom));background:#171a15;border-top:1px solid var(--border)}.mobile-nav a{border-color:transparent;font-size:13px;padding:0 7px}#home-metrics{grid-template-columns:minmax(0,1fr);gap:8px}.metrics time{white-space:normal}.top .links a{font-size:13px}}
"""

PREVIEW_VIEWS = {"home": "Home", "play": "Play", "center": "Control Center", "activity": "Activity", "settings": "Settings"}
PREVIEW_WAKE = {
    "checking": "Request sent · checking",
    "reachable": "Peer replied",
    "unconfirmed": "No Tailscale reply confirmed",
    "not_configured": "Request sent · reachability check unavailable",
}
PREVIEW_JOB_STATES = {
    "queued": "Queued", "claimed": "Claimed", "expired": "Expired before start",
    "unknown_result": "Outcome unknown", "interrupted": "Interrupted · check the PC",
    "canceled": "Canceled before start", "launch_requested": "Launch requested",
    "detected": "Detected", "detected_steam": "Steam found",
    "detected_no_steam": "Steam not found", "not_found": "Not found",
    "not_ready": "Agent not ready", "blocked_cs2": "Blocked while CS2 is running",
    "failed": "Failed", "completed": "Completed", "partial": "Partially completed",
    "skipped": "Skipped on Windows",
    **{code: outcome[0] for code, outcome in SESSION_OUTCOMES.items()},
}


def describe_job(action, state, stage, reason, detail, steam, steps=None):
    """Display bounded claims from the recorded outcome, not guesses from a phase alone."""
    diagnostics = []
    if action == "do-all" and type(stage) is int and 0 <= stage < len(DO_ALL_STAGES):
        if state not in {"queued", "expired", "canceled"}:
            diagnostics.append(f"Last step: {DO_ALL_STAGES[stage]}")
        if detail in DO_ALL_DETAILS:
            diagnostics.append(f"Last report: {DO_ALL_DETAILS[detail][1]}")
    if state in {"expired", "canceled"}:
        return "Cafe did not start this request.", diagnostics
    if action in CENTER_ACTIONS and state in CENTER_RESULTS:
        return CENTER_RESULTS[state][1], diagnostics
    if action in SESSION_ACTIONS and state in SESSION_OUTCOMES:
        return SESSION_OUTCOMES[state][1], diagnostics
    confirmed = []
    if action == "do-all" and steps in ("0", "1", "2", "3", "4", "5", "6", "7"):
        confirmed = [label for bit, label in ((1, "Profile applied."), (2, "Game graphics applied."),
                                               (4, "Play + Exec completed."))
                     if int(steps) & bit]
        if confirmed:
            diagnostics.append("Windows confirmed: " + " ".join(confirmed))
    prefix = " ".join(part for part in (STEAM_FACTS.get(steam, ""), *confirmed) if part)
    if action == "do-all" and reason in STEAM_BLOCKERS:
        return " ".join(part for part in (prefix, STEAM_BLOCKERS[reason],
                                           "No FACEIT, profile, graphics, or CS2 launch steps ran.") if part), diagnostics
    if action == "shutdown-pc" and state in {"unknown_result", "interrupted"}:
        return "Shutdown acceptance is unknown. Loss of contact does not prove the PC is off. Check the PC; Cafe will not resend the command.", diagnostics
    if state in {"unknown_result", "interrupted"}:
        unknown = "Cafe could not confirm the outcome. Check the PC before trying again; some steps may have run."
        return (prefix + " " + unknown if prefix else unknown), diagnostics
    if state == "blocked_cs2":
        blocked = "Windows reported that CS2 was running and blocked this request."
        return (prefix + " " + blocked if prefix else blocked), diagnostics
    if action == "do-all":
        before_play = reason in DO_ALL_REASONS and state in {"failed", "skipped"} and not confirmed
        if reason in DO_ALL_REASONS:
            no_changes = (" Profile and graphics were not changed, and Cafe did not start CS2." if before_play
                          else " Earlier steps may have changed settings.")
            return " ".join(part for part in (prefix, DO_ALL_REASONS[reason] + no_changes) if part), diagnostics
        if state == "completed":
            return "Cafe reported that profile, graphics, and Play + Exec completed in order.", diagnostics
        if state == "partial":
            partial = "Do All only partially completed. Check the PC before retrying; unconfirmed steps may have changed settings."
            return (prefix + " " + partial if prefix else partial), diagnostics
        if state in {"skipped", "failed", "not_ready"}:
            return (prefix + " " if prefix else "") + "Do All did not complete. Windows did not report a specific blocker.", diagnostics
    if state == "launch_requested":
        return "Windows accepted the launch request; the app window was not confirmed.", diagnostics
    if state == "failed":
        return "Windows reported that this action failed.", diagnostics
    return "", diagnostics


def describe_timing(made, claimed, recorded, preflight_ms, worker_ms):
    if claimed is None:
        return []
    # ProDesk intervals use ProDesk timestamps only, never the Windows clock.
    # Suppress impossible intervals after a backward clock adjustment.
    labels = []
    if made <= claimed <= made + 12:
        labels.append(f"ProDesk queue to pickup: {round((claimed - made) * 1000)} ms")
    if recorded is not None and claimed <= recorded <= claimed + 390:
        labels.append(f"ProDesk pickup to result recorded: {round((recorded - claimed) * 1000)} ms")
    if preflight_ms is not None and worker_ms is not None:
        labels.append(f"Windows preflight before action worker: {preflight_ms} ms")
        labels.append(f"Windows action worker (not app ready): {worker_ms} ms")
    elif recorded is not None:
        labels.append("Windows action timing not reported.")
    return labels


def preview_snapshot(remote):
    """Read existing telemetry without sending a probe, cleaning up jobs or writing state."""
    now = remote.clock()
    device = remote.db.execute("SELECT deadline, seen, ready, enrolled FROM device WHERE id=1").fetchone()
    paired = bool(device and device[0] > now)
    enrolled = paired and bool(device[3])
    seen = device[1] if enrolled else None
    fresh = seen is not None and 0 <= now - seen <= 15
    if not paired:
        agent = "Not paired"
    elif not enrolled or seen is None:
        agent = "Waiting for first check-in"
    elif not fresh:
        agent = "No recent check-in"
    else:
        agent = "Ready" if device[2] else "Connected · not ready"
    wake = remote.last_wake() if enrolled else None
    if wake and wake["status"] == "checking":
        state = remote.confirmation.state if remote.confirmation else None
        if state in ("reachable", "unconfirmed"):
            wake["status"] = state
    jobs, receipts, claimed_receipts = [], [], set()
    for (job_id, action, state, made, expires, profile, revision, stage, reason, detail, steam, stopping,
         claimed, recorded, preflight_ms, worker_ms, steps) in remote.db.execute(
        "SELECT j.id,j.action,j.state,j.made,j.expires,p.profile,p.revision,d.stage,r.reason,t.detail,t.steam,d.cancel,"
        "m.claimed,m.recorded,m.preflight_ms,m.worker_ms,o.steps FROM job j "
        "LEFT JOIN job_play p ON p.id=j.id LEFT JOIN job_do_all d ON d.id=j.id "
        "LEFT JOIN job_do_all_reason r ON r.id=j.id LEFT JOIN job_do_all_detail t ON t.id=j.id "
        "LEFT JOIN job_timing m ON m.id=j.id LEFT JOIN job_do_all_outcomes o ON o.id=j.id ORDER BY j.made DESC, j.rowid DESC LIMIT 8"
    ):
        if expires <= now and state in ("queued", "claimed"):
            state = "expired" if state == "queued" else "unknown_result"
        label = ACTIONS.get(action, PLAY_ACTIONS.get(action, SESSION_ACTIONS.get(action, CENTER_ACTIONS.get(action, "Desktop action"))))
        if action in PLAY_ACTIONS and profile in PLAY_PROFILES and type(revision) is int:
            label = f"{label} - {profile}, revision {revision}"
        outcome = PREVIEW_JOB_STATES.get(state, CENTER_RESULTS.get(state, ("Status unavailable",))[0])
        summary, diagnostics = describe_job(action, state, stage, reason, detail, steam, steps)
        if revision is not None and type(revision) is int and profile in PLAY_PROFILES:
            diagnostics.append(f"Published profile revision: {revision}")
        diagnostics.extend(describe_timing(made, claimed, recorded, preflight_ms, worker_ms))
        row_key = hashlib.sha256(("activity:" + job_id).encode()).hexdigest()[:24]
        jobs.append((row_key, label, outcome, made, summary, diagnostics))
        inline = outcome
        if state == "claimed":
            claimed_receipts.add(job_id)
            inline = "Picked up by Windows"
            if stopping:
                inline = "Stop requested"
            elif detail in DO_ALL_DETAILS and DO_ALL_DETAILS[detail][0] == stage:
                inline = DO_ALL_DETAILS[detail][1]
            elif action == "do-all" and type(stage) is int and 0 <= stage < len(DO_ALL_STAGES):
                inline = DO_ALL_STAGES[stage]
        elif reason in DO_ALL_REASONS:
            inline = DO_ALL_REASONS[reason]
        receipts.append((job_id, inline, state not in {"queued", "claimed"}))
    if wake:
        if fresh and device[2] and seen >= wake["at"]:
            wake_text, wake_done = "PC ready", True
        elif wake["status"] == "reachable":
            wake_text, wake_done = "PC reached · waiting for Cafe", now - wake["at"] >= 120
            if wake_done:
                wake_text = "PC reached · Cafe not confirmed"
        else:
            wake_text = PREVIEW_WAKE.get(wake["status"], "Wake status unavailable")
            wake_done = wake["status"] != "checking"
        receipts.append((f'wake:{wake["at"]}', wake_text, wake_done))
    return {"paired": paired, "enrolled": enrolled, "agent": agent, "seen": seen, "wake": wake,
            "jobs": jobs, "receipts": receipts, "claimed_receipts": claimed_receipts, "now": now}


def preview_time(value):
    if value is None:
        return "Not recorded"
    stamp = time.gmtime(value)
    return f'<time datetime="{time.strftime("%Y-%m-%dT%H:%M:%SZ", stamp)}">{time.strftime("%b %d · %H:%M UTC", stamp)}</time>'


def elapsed_checkin(seen, now, label="Last seen"):
    if seen is None:
        return "No check-in recorded"
    seconds = max(0, int(now - seen))
    if seconds < 5:
        return f"{label} just now"
    if seconds < 60:
        return f"{label} {seconds} sec ago"
    if seconds < 3600:
        return f"{label} {seconds // 60} min ago"
    if seconds < 86400:
        return f"{label} {seconds // 3600} hr ago"
    return f"{label} {seconds // 86400} d ago"


def fresh_job_contact(seen, now):
    return seen is not None and 0 <= now - seen <= 15


def render_active_job(active, fresh, now):
    if not active:
        return '<div id="live-job" data-live></div>'
    job_id, action, state, profile, stage, stopping, detail, seen = active
    esc = html.escape
    title = ACTIONS.get(action, PLAY_ACTIONS.get(action, SESSION_ACTIONS.get(action, CENTER_ACTIONS.get(action, "Desktop action"))))
    if profile in PLAY_PROFILES:
        title += f" · {profile}"
    stage = stage if type(stage) is int and 0 <= stage < len(DO_ALL_STAGES) else 0
    steps = ""
    if stopping:
        label = "Stop requested"
        hint = "Windows has been asked to stop. Steps already applied may remain."
    elif state == "queued":
        label = "Waiting for the Home Agent"
        hint = "This job is queued on the ProDesk. No second request is needed."
    elif action == "do-all":
        label = DO_ALL_STAGES[stage]
        hints = ("Checking the signed-in Steam session on Windows.",
                 "Checking the FACEIT website and Anti-Cheat session on Windows.",
                 "Applying the selected published profile.",
                 "Applying the profile’s graphics settings.",
                 "Passing the final checks and requesting CS2 launch.")
        hint = hints[stage]
        if detail in DO_ALL_DETAILS and DO_ALL_DETAILS[detail][0] == stage:
            _, label, hint = DO_ALL_DETAILS[detail]
        steps = '<ol class="job-steps" aria-label="Do All phase">' + "".join(
            f'<li{(" aria-current=step" if i == stage else "")}><span>{esc(name)}</span></li>'
            for i, name in enumerate(("Steam", "FACEIT", "Profile", "Graphics", "CS2"))
        ) + "</ol>"
    else:
        label = "Waiting for Windows to report"
        hint = "The Home Agent picked up this request."
    if state == "claimed":
        if fresh_job_contact(seen, now):
            hint += " " + elapsed_checkin(seen, now, "Last progress") + "."
        elif seen is not None:
            hint += " No recent job progress. Windows may still be working."
        elif not fresh:
            hint += " The Home Agent has not checked in recently."
    stop = ""
    if action == "do-all" and not stopping:
        stop = ('<form method="post" action="/do-all-stop"><input type="hidden" name="action" value="">'
                f'<input type="hidden" name="id" value="{esc(job_id)}">'
                '<button type="submit" data-inline-action="stop">Stop Do All</button></form>')
    return (f'<section id="live-job" data-live class="card job-live" aria-label="Active job">'
            f'<p class="eyebrow">Active job</p><h2>{esc(title)}</h2><p class="job-phase">{esc(label)}</p>'
            f'<p class="muted">{esc(hint)}</p>{steps}{stop}</section>')


def render_recent_jobs(rows):
    esc = html.escape
    jobs = []
    for key, action, state, made, summary, diagnostics in rows:
        notes = "".join(f'<li>{esc(note)}</li>' for note in diagnostics)
        detail = (f'<details><summary>Show diagnostics</summary><ul>{notes}</ul></details>'
                  if notes else "")
        summary_html = f'<p class="job-summary">{esc(summary)}</p>' if summary else ""
        jobs.append(f'<li data-activity-row="{esc(key)}"><div class="job-row"><strong>{esc(action)}</strong><span class="job-state">{esc(state)}</span>'
                    f'<span class="muted">{preview_time(made)}</span></div>{summary_html}{detail}</li>')
    return ('<div id="recent-jobs" data-live><p class="sr-only" role="status" data-jobs-announcement></p>'
            f'<ol class="jobs">{"".join(jobs)}</ol>'
            f'<p class="time-note" data-no-jobs{" hidden" if jobs else ""}>No recent jobs recorded.</p></div>')


def render_dashboard(remote, view, *, notice="", token="", confirm="", deployment=None, receipt_ids=(), profile_admin=False, profile_admin_link="", notifications=False):
    route = "/"
    data = preview_snapshot(remote)
    esc = html.escape
    nav = "".join(
        f'<a href="{route}?view={key}"' + (' aria-current="page"' if key == view else '') + f'>{label}</a>'
        for key, label in PREVIEW_VIEWS.items()
    )
    wake = data["wake"]
    ready = data["agent"] == "Ready"
    active = remote.dashboard_active_job()
    busy = active is not None
    preferred, pins = remote.preferences()
    allowed = remote.allowed_actions() if ready else ()
    now = data["now"]
    wake_age = now - wake["at"] if wake else None
    waiting_wake = wake_age is not None and 0 <= wake_age < 120 and not ready
    wake_disabled = (
        not data["enrolled"] or data["seen"] is None or ready or busy
        or (wake_age is not None and wake_age < 20)
        or (waiting_wake and data["seen"] < wake["at"] and wake["status"] in ("checking", "reachable"))
    )
    can_start_agent, starter_note = remote.starter_status() if view in {"home", "center"} else (False, "")
    refresh_seconds = 2 if busy or starter_note.startswith("Request sent.") else 4 if waiting_wake or view == "center" else 12
    refresh = '<script src="/home-remote.js" defer></script>' if not token and not confirm else ""
    fresh = data["agent"] in ("Ready", "Connected · not ready")
    build, agent_release, paused = remote.agent_about() if data["enrolled"] else (None, None, False)
    paused = paused and fresh and not ready
    working = bool(active and active[2] == "claimed" and fresh_job_contact(active[-1], now))
    agent_status = "Paused" if paused else "Working" if working else data["agent"]
    checked = elapsed_checkin(data["seen"], now)
    play_advert = remote.allowed_play() if ready else None
    capabilities = set(play_advert or ()) & PLAY_ENABLED
    play_hint = remote.play_hint() if fresh else None

    def desktop_reason(action):
        if busy:
            return "Another job is active. Wait for its result or check Activity."
        if not data["enrolled"]:
            return "Pair a Windows PC in Settings first."
        if data["seen"] is None:
            return "Waiting for the first Home Agent check-in."
        if not fresh:
            return "No recent Home Agent check-in. " + checked + ". Check that the PC is signed in and the agent is running."
        if paused:
            return "Cafe Home Agent is paused. Resume it from the Windows tray."
        if not ready:
            if play_hint == "launcher_missing":
                return PLAY_BLOCKERS[play_hint]
            return "The agent checked in but is not ready. Check its tray status on Windows; resume it if paused."
        if action in PLAY_ACTIONS:
            if play_advert is None:
                return "Update the Home Agent on Windows to use Play controls."
            if action not in capabilities or (action == "do-all" and not DO_ALL_REQUIRED <= capabilities):
                return play_blocker_text(action, play_hint)
        elif action in SESSION_ACTIONS:
            permitted = set(play_advert or ())
            needed = {"close-cs2", "end-cs2"} if action == "end-cs2" else {action}
            if action == "shutdown-pc":
                if remote.recent_shutdown():
                    return "A shutdown was recently requested. Check the PC before making another request."
                if action not in permitted:
                    return "Update the Home Agent, allow shutdown in Windows Settings, unlock Windows and close CS2."
            if not needed <= permitted:
                return "Update the Home Agent, unlock Windows, and allow this action in Home PC Remote Control."
        elif action not in allowed:
            return "Enable this action in Home PC Remote Control on Windows."
        return ""

    def power_reason():
        if not data["enrolled"] or data["seen"] is None:
            return "Pair the PC and wait for its first check-in before waking it."
        if busy:
            return "Wait for the active job first."
        if wake_disabled:
            return "A recent wake request is still being checked."
        return ""

    reach_label = "Not recently verified"
    reach_info = "Reachability is checked after a wake request, not continuously."
    wake_label = "No wake check recorded"
    wake_time = "No request time recorded"
    if wake:
        wake_label = PREVIEW_WAKE.get(wake["status"], "Status unavailable")
        wake_time = preview_time(wake["at"])
        if wake["status"] == "checking":
            reach_label, reach_info = "Checking after wake", "Waiting for the configured Tailscale peer to reply."
        elif wake["status"] == "reachable":
            reach_label, reach_info = "Peer replied at last check", "A past reply does not prove the PC is still online."
        elif wake["status"] == "unconfirmed":
            reach_label, reach_info = "Not confirmed", "No reply does not prove the PC is off."
    def status_slot(key):
        last = ""
        if key == "shutdown-pc":
            previous = remote.db.execute(
                "SELECT state,expires FROM job WHERE action='shutdown-pc' ORDER BY made DESC,rowid DESC LIMIT 1"
            ).fetchone()
            if previous:
                state, expires = previous
                if expires <= now and state in {"queued", "claimed"}:
                    state = "expired" if state == "queued" else "unknown_result"
                last = PREVIEW_JOB_STATES.get(state, "Status unavailable")
        note = (f'<p class="inline-status" data-control-status="{esc(key)}" '
                f'data-last-status="{esc(last)}" role="status">{esc(last)}</p>')
        if key not in {"wake", "stop"}:
            note += (f'<details class="time-note" data-control-timing="{esc(key)}" hidden>'
                     '<summary>Timing on this device</summary><p>Elapsed since tapping the button.</p><ul></ul></details>')
        return note

    def control_form(kind, label, value="", inactive=False, *, reason="", inline=False, scope=None):
        action_id = f"{kind}-{value or 'main'}"
        describe = f' aria-describedby="{action_id}-why"' if reason else ""
        inline_key = value or kind
        marker = f' data-inline-action="{esc(inline_key)}"' if inline else ""
        scope_input = f'<input type="hidden" name="scope" value="{esc(scope)}">' if scope is not None else ""
        if scope is not None:
            marker = f' data-center-action="{esc(value)}"'
        slot = status_slot(inline_key) if inline and kind != "wake" else ""
        return (
            f'<form method="post" action="/{kind}">'
            f'<input type="hidden" name="action" value="{esc(value)}">'
            f'<input type="hidden" name="id" value="{secrets.token_urlsafe(24)}">'
            f'{scope_input}'
            f'<button class="{kind}-button"{" disabled" if inactive else ""}{describe}{marker}>{esc(label)}</button>{slot}'
            f'{f"<p class=control-why id={action_id}-why>{esc(reason)}</p>" if reason else ""}</form>'
        )

    def quick_button(action):
        if action == "do-all":
            reason = desktop_reason(action)
            if not preferred and not reason:
                reason = "Choose a default profile in Settings or run Do All from Play."
            return ('<form method="post" action="/play-action">'
                    f'<input type="hidden" name="profile" value="{esc(preferred or "")}">'
                    f'<input type="hidden" name="id" value="{secrets.token_urlsafe(32)}">'
                    '<button type="submit" name="action" value="do-all" data-inline-action="do-all"'
                    f'{" disabled" if reason else ""}{" aria-describedby=shortcut-do-all-why" if reason else ""}>'
                    f'Do All{(" · " + esc(preferred)) if preferred else ""}</button>{status_slot("do-all")}'
                    f'{f"<p class=control-why id=shortcut-do-all-why>{esc(reason)}</p>" if reason else ""}</form>')
        reason = desktop_reason(action)
        return control_form("action", PINNABLE[action], value=action, inactive=bool(reason), reason=reason, inline=True)

    def profile_options(selected, first="Choose a profile"):
        return f'<option value="">{esc(first)}</option>' + "".join(
            f'<option value="{esc(name)}"{" selected" if name == selected else ""}>{esc(name)}</option>'
            for name in PLAY_PROFILES
        )

    def metric(label, title, detail):
        return f'<div class="card"><dt>{esc(label)}</dt><dd>{esc(title)}</dd><p class="time-note">{detail}</p></div>'
    headline = "Cafe ready" if ready else agent_status
    home_hint = ("Windows checked in and the Home Agent can accept actions." if ready else
                 "There is no current Home Agent check-in. This alone does not tell us whether the PC is powered on."
                 if not fresh and data["seen"] is not None else checked + ".")
    if working:
        headline, home_hint = "Cafe working", "A Windows job is already active. Watch its progress above."
    elif paused:
        headline, home_hint = "Cafe paused", "Resume the Home Agent from the Windows tray when you’re ready."
    elif not ready and waiting_wake and data["seen"] is not None and data["seen"] < wake["at"]:
        if wake["status"] == "reachable":
            headline = "PC replied; waiting for Cafe"
            home_hint = "Tailscale reached the PC. This does not confirm Windows sign-in or that Cafe is ready."
        elif wake["status"] == "unconfirmed":
            headline = "Wake not confirmed"
            home_hint = "Tailscale did not receive a reply. Check the PC or try again; no reply does not prove it is off."
        elif wake["status"] in ("checking", "not_configured"):
            headline = "Wake sent"
            home_hint = ("Waiting for the PC to reply over Tailscale." if wake["status"] == "checking" else
                         "Waiting for the Home Agent to check in. Tailscale reachability is not configured.")
    agent_card = f"""<h2 class="agent-title" id="agent-title">Cafe Home Agent</h2>
      <dl><dt>Status</dt><dd>{esc(agent_status)}</dd>
      <dt>Last check-in</dt><dd>{esc(checked)}</dd></dl>"""
    if view == "center":
        report, starter = remote.center_report(), remote.center_starter()
        versions = report.get("versions", {})
        updates = report.get("updates", {})
        health = {
            "cafe": "Verified install" if "cafe" in versions else "Unknown",
            "agent": (agent_status if fresh else "Unknown"),
            "controller": "Verified in use" if "controller" in versions else "Unknown",
            "starter": "Connected" if starter else "Unknown",
        }
        if starter and starter[0]:
            versions = dict(versions, starter=starter[0])
        rows = []
        for key, label in CENTER_COMPONENTS.items():
            expires = starter[1] + STARTER_HEARTBEAT_TTL if key == "starter" and starter else (
                data["seen"] + 15 if key != "starter" and fresh else now
            )
            # Windows checks are required again on submit and at execution.
            ttl = max(0, int((expires - now) * 1000))
            update = updates.get(key) if key != "starter" or (
                starter and starter[0] and starter[0] == report.get("starter_version")
            ) else None
            rows.append(f'<div class="card" data-component="{key}" data-center-ttl="{ttl}"><dt>{label}</dt>'
                        f'<dd>Installed version <strong>{esc(versions.get(key, "Unknown"))}</strong></dd>'
                        f'<dd>Health <strong>{esc(health[key])}</strong></dd>'
                        f'<dd>Updates <strong>{esc(CENTER_UPDATES.get(update, "Unknown"))}</strong></dd></div>')
        scope = remote.center_scope()
        controls = []
        for key, label in {"start-agent": "Start Home Agent", **CENTER_ACTIONS}.items():
            if key == "start-agent":
                reason = starter_note if not (can_start_agent and starter) else ""
                if not starter and can_start_agent:
                    reason = "Wait for a fresh Managed Starter check-in."
            else:
                # Explain only observed gates. The report does not distinguish
                # missing local opt-in from CS2, lock or other Windows checks.
                reason = ""
                if busy:
                    reason = "Another job is active. Wait for its result or check Activity."
                elif key not in report.get("allowed", ()):
                    if not data["enrolled"]:
                        reason = "Pair a Windows PC in Settings first."
                    elif not fresh:
                        reason = "Wait for a recent Home Agent check-in."
                    elif not report:
                        reason = "The Home Agent has not reported compatible Control Center information."
                    elif key == "resume-agent" and not paused:
                        reason = "The Home Agent is not paused."
                    elif key != "resume-agent" and paused:
                        reason = "Resume the Home Agent first."
                    elif not ready and key != "resume-agent":
                        reason = "Wait for the Home Agent to become ready."
                    else:
                        reason = ("Not currently allowed by Windows. Check the Control Center permissions in the "
                                  "Home Agent tray Settings, unlock Windows and close CS2.")
            inactive = bool(reason) if key == "start-agent" else busy or key not in report.get("allowed", ())
            controls.append(control_form("center-action", label, value=key, inactive=inactive,
                                         reason=reason, scope=scope))
        registration = remote.starter_registration()
        windows_guide = (
            '<section class="card" aria-label="One-time Windows setup" id="center-windows-guide">'
            '<h3>One-time Windows setup</h3>'
            '<p>On your PC, right-click Cafe Home Agent in the tray, choose Settings, and tick only the '
            'remote actions you want to allow:</p>'
            '<ul><li>Pause Home Agent from Control Center</li>'
            '<li>Resume Home Agent from Control Center</li>'
            '<li>Restart Home Agent from Control Center</li>'
            '<li>Check for updates from Control Center</li></ul>'
            '<p>Press <strong>Save allowed actions</strong>. Keep Windows unlocked and close CS2 before using '
            'these controls. Start Home Agent separately needs an enabled, connected Managed Starter. '
            'This dashboard cannot grant Windows permissions.</p></section>'
        ) if not confirm else ""
        legacy_action = ""
        if confirm == "legacy-starter":
            controls = []  # distinct destructive confirmation, never another remote action
            proof = remote.legacy_starter_retirement_confirmation()
            if proof:
                form_id, scope = proof
                legacy_action = (
                    '<section class="card" aria-label="Confirm legacy Starter registration removal">'
                    '<h3>Remove the old legacy Starter registration only?</h3>'
                    '<p>This removes phone Start Agent access for the old receiver on the dashboard. '
                    'It does not unpair the PC, stop the Home Agent, change Windows settings, startup, jobs, '
                    'or install/enable a new Starter. Only proceed if the old receiver is already off or removed.</p>'
                    '<form method="post" action="/retire-legacy-starter">'
                    f'<input type="hidden" name="id" value="{esc(form_id)}">'
                    f'<input type="hidden" name="scope" value="{esc(scope)}">'
                    '<button type="submit" name="confirm" value="remove-legacy-starter">Confirm removal of old Starter registration</button>'
                    '</form><div class="links"><a href="/?view=center">Cancel</a></div></section>'
                )
            else:
                legacy_action = ('<p class="muted">Legacy Starter removal is unavailable. '
                                 'Check the registration and wait for any receiver or job activity to finish.</p>'
                                 '<div class="links"><a href="/?view=center">Back to Control Center</a></div>')
        elif registration == "Legacy":
            legacy_action = ('<div class="links"><a href="/?view=center&amp;confirm=legacy-starter">'
                             'Remove legacy Starter registration</a></div>')
        live_attr = "" if confirm == "legacy-starter" else " data-live"
        main = (f'<section class="section" id="control-center"{live_attr}><dl class="metrics">{"".join(rows)}</dl>'
                f'<p class="muted" id="starter-registration">Starter registration: <strong>{esc(registration)}</strong>. Registration is not receiver readiness.</p>'
                f'{legacy_action}'
                f'<div class="actions">{"".join(controls)}</div>'
                f'<p role="status">{esc(remote.center_start_status())}</p>'
                f'{windows_guide}'
                '<p class="muted">Controls need Windows permission and an idle, unlocked PC with CS2 closed. '
                'See Activity for results.</p>'
                '</section>')
    elif view == "home":
        power = ('<p class="pc-ready">PC ready</p>' if ready else
                 control_form("wake", "Power on", inactive=wake_disabled, reason=power_reason(), inline=True))
        starter = control_form("start-agent", "Start Home Agent", inactive=not can_start_agent,
                               reason=starter_note)
        quick = "".join(quick_button(action) for action in pins)
        remainder = "".join(quick_button(action) for action in PINNABLE if action not in pins)
        main = f"""<div id="home-status" data-live>
          <div class="hero"><p class="eyebrow">Gaming PC · live status</p><div role="status">
          <h2 data-home-headline>{esc(headline)}</h2><p class="muted" data-home-hint>{esc(home_hint)}</p></div></div></div>
          <section class="card" id="home-power" aria-label="PC power" data-live><div class="actions">{power}{starter}</div>{status_slot("wake")}</section>
          <section class="card section" id="home-controls" data-live><div class="top"><h2>Pinned controls</h2>
          <a href="/?view=settings#quick-controls">Edit shortcuts</a></div>
          {('<div class="actions quick-grid">' + quick + '</div>') if quick else '<p class="muted">No shortcuts pinned.</p>'}
          <details class="more-controls"><summary>Other controls</summary><div class="actions quick-grid">{remainder}</div></details></section>
          <dl id="home-metrics" data-live class="metrics">
          {metric("Cafe Home Agent", agent_status, esc(checked))}
          {metric("PC reachability", reach_label, esc(reach_info))}
          {metric("Last power-on check", wake_label, "Request sent: " + wake_time if wake else wake_time)}</dl>"""
    elif view == "activity":
        main = f"""<section class="card section"><h2>Recent jobs</h2><p class="muted">What Windows reported. Times are when jobs were queued.</p>
          {render_recent_jobs(data["jobs"])}</section>"""
    elif view == "play":
        options = profile_options(preferred)
        profile_ready = any(not desktop_reason(action) for action in PLAY_ACTIONS if action != "rdyrepeek")
        repeek_reason = desktop_reason("rdyrepeek")

        def play_button(action):
            reason = desktop_reason(action)
            desc = f' aria-describedby="play-{action}-why"' if reason else ""
            why = f'<p id="play-{action}-why" class="control-why">{esc(reason)}</p>' if reason else ""
            return (f'<div class="inline-control"><button type="submit" form="play-profile" name="action"{desc}'
                    f' data-inline-action="{esc(action)}" value="{esc(action)}"'
                    f'{" disabled" if reason else ""}>{esc(PLAY_ACTIONS[action])}</button>{status_slot(action)}{why}</div>')

        hint = "Actions run on the paired Windows PC using its published profile revision."
        if busy or not ready or play_advert is None:
            hint = desktop_reason("do-all")
        buttons = "".join(play_button(action) for action in ("apply-profile", "apply-graphics", "play-exec", "do-all"))
        close_reason = desktop_reason("close-cs2")
        force_reason = desktop_reason("end-cs2")
        force_candidate = remote.session_force_candidate()
        force_id = force_candidate if not force_reason else None
        def session_form(action, reason="", confirmation_id=None):
            label = "Confirm end CS2 task" if confirmation_id else SESSION_ACTIONS[action]
            desc = f' aria-describedby="{action}-why"' if reason else ""
            extra = (f'<input type="hidden" name="close_id" value="{esc(confirmation_id)}">'
                     if confirmation_id else "")
            why = f'<p id="{action}-why" class="control-why">{esc(reason)}</p>' if reason else ""
            return (f'<form method="post" action="/session-action">'
                    f'<input type="hidden" name="id" value="{secrets.token_urlsafe(32)}">{extra}'
                    f'<button type="submit" name="action" value="{action}" data-inline-action="{action}"'
                    f'{desc}{" disabled" if reason else ""}>{label}</button></form>{why}')
        force_details = (
            '<details class="section"><summary>End CS2 task</summary>'
            '<p class="time-note">CS2 did not close normally. Ending the task can disconnect you from a match '
            'and lose unsaved changes. This only applies to the same CS2 instance.</p>'
            + session_form("end-cs2", confirmation_id=force_id) + "</details>" if force_id else "")
        if force_candidate and force_reason and not busy:
            force_details = f'<p class="control-why">End CS2 task is unavailable. {esc(force_reason)}</p>'
        shutdown_reason = desktop_reason("shutdown-pc")
        if shutdown_reason:
            shutdown_control = (f'<button type="button" disabled>Shut down gaming PC</button>'
                                f'<p class="control-why">{esc(shutdown_reason)}</p>')
        else:
            shutdown_control = (
                '<details class="section"><summary>Shut down gaming PC</summary>'
                '<p class="control-why">Save your work first. Windows will request a normal shutdown, '
                'not force apps to close. Close this confirmation without submitting to cancel.</p>'
                '<form method="post" action="/session-action">'
                f'<input type="hidden" name="id" value="{secrets.token_urlsafe(32)}">'
                f'<label><input type="checkbox" name="confirm" value="{remote.shutdown_confirmation()}" required> '
                'I confirm that I want to shut down my gaming PC.</label>'
                '<button type="submit" name="action" value="shutdown-pc" data-inline-action="shutdown-pc">'
                'Confirm shutdown</button> <button type="reset">Cancel</button></form></details>')
        session_controls = f"""<section class="card section"><h2>Session controls</h2>
          <p class="muted">These controls act on your paired Windows PC, not this phone.</p>
          <div id="session-close-control" data-live>{session_form("close-cs2", close_reason)}{status_slot("close-cs2")}</div>
          <div id="session-force-control" data-live>{force_details}{status_slot("end-cs2")}</div>
          <div id="session-shutdown-control" class="section" data-live>{shutdown_control}{status_slot("shutdown-pc")}</div>
          <div class="section"><button type="button" aria-describedby="faceit-signout-why" disabled>Sign out of FACEIT Anti-Cheat</button>
          <p id="faceit-signout-why" class="control-why">Not enabled. The installed client's sign-out control and result must be verified first.</p></div>
          </section>"""
        main = f"""<section class="card section" id="play-controls" data-live><h2>Profile actions</h2><p class="muted">{esc(hint)}</p>
          <form method="post" action="/play-action" id="play-profile" class="section">
            <input type="hidden" name="id" value="{secrets.token_urlsafe(32)}">
            <label for="play-profile-name">Profile</label>
            <select name="profile" id="play-profile-name" required{" disabled" if not profile_ready else ""}>{options}</select>
            <div class="actions">{buttons}</div>
          </form>
          <p class="time-note">Do All opens Steam if closed and allowed and waits for its signed-in session. It reuses verified FACEIT sessions when possible and runs logFc when verification is needed. Finish any manual FACEIT sign-in on the Windows PC.</p></section>
          <details class="card section" id="faceit-controls" data-live><summary>FACEIT tools</summary>
            <p class="muted">logFc uses the selected profile. Readiness checks run only on the PC.</p>
            <div class="actions">{play_button("logfc")}
              <form method="post" action="/play-action">
                <input type="hidden" name="id" value="{secrets.token_urlsafe(32)}">
                <button type="submit" name="action" value="rdyrepeek" data-inline-action="rdyrepeek"{" disabled aria-describedby=play-rdyrepeek-why" if repeek_reason else ""}>rdyrepeek</button>{status_slot("rdyrepeek")}
                {f'<p id="play-rdyrepeek-why" class="control-why">{esc(repeek_reason)}</p>' if repeek_reason else ""}
              </form>
            </div></details>{session_controls}"""
    else:
        label = ("Paired PC" if data["enrolled"] else "Pairing pending") if data["paired"] else "No active pairing"
        pairing = ""
        if token:
            pairing = f"""<p class="time-note">On the Windows PC, open Home PC Remote Control in Cafe and enter this secret within ten minutes.</p>
                <p class="notice"><code>{esc(token)}</code></p><div class="links"><a href="/?view=settings">Done</a></div>"""
        elif confirm == "pair":
            replacing = data["paired"]
            label = "Replace pairing?" if replacing else "Pair a PC"
            info = ("This revokes the existing pairing immediately. The PC must be paired again."
                    if replacing else "Generate a one-time secret to enter in Cafe on the Windows PC.")
            pairing = f'<p class="time-note">{info}</p><div class="actions">'
            pairing += control_form("pair", "Confirm replacement" if replacing else "Generate pairing secret")
            pairing += '</div><div class="links"><a href="/?view=settings">Cancel</a></div>'
        elif confirm == "revoke" and data["paired"]:
            label = "Unpair this PC?"
            pairing = '<p class="time-note">This removes remote access. It does not undo an action already started.</p>'
            pairing += '<div class="actions">' + control_form("revoke", "Confirm unpair") + '</div>'
            pairing += '<div class="links"><a href="/?view=settings">Cancel</a></div>'
        else:
            pairing = ('<div class="links"><a href="/?view=settings&amp;confirm=pair">Replace pairing</a>'
                       '<a href="/?view=settings&amp;confirm=revoke">Unpair PC</a></div>'
                       if data["paired"] else '<div class="links"><a href="/?view=settings&amp;confirm=pair">Pair a PC</a></div>')
        preference_card = ""
        if not token and not confirm:
            def pin_options(selected):
                return '<option value="">No shortcut</option>' + "".join(
                    f'<option value="{value}"{" selected" if value == selected else ""}>{esc(title)}</option>'
                    for value, title in PINNABLE.items()
                )
            fields = "".join(
                f'<label for="pin-{i + 1}">Shortcut {i + 1}</label>'
                f'<select id="pin-{i + 1}" name="pin{i + 1}">{pin_options(pins[i] if i < len(pins) else "")}</select>'
                for i in range(3)
            )
            preference_card = f"""<section id="quick-controls" class="card section"><h2>Pinned controls</h2>
              <p class="muted">Choose up to three shortcuts and a default Play profile. This is shared across your phone and laptop.</p>
              <form method="post" action="/preferences" class="preferences">
                <input type="hidden" name="id" value="{secrets.token_urlsafe(24)}">
                <label for="default-profile">Default profile</label>
                <select name="profile" id="default-profile">{profile_options(preferred, "Ask each time")}</select>
                {fields}<button type="submit">Save shortcuts</button></form></section>"""
        about_card = ""
        if not token and not confirm:
            if build:
                agent_build = "Build " + esc(build)
                if agent_release:
                    agent_build += " · Cafe " + esc(agent_release)
            else:
                agent_build = "Not reported" if data["enrolled"] else "No paired PC"
            build_hint = esc(checked) if build else "Older agents may not report a build."
            dashboard_build = esc(deployment["revision"]) if deployment else "Not verified"
            deployed_at = preview_time(deployment["at"]) if deployment else "Not recorded"
            about_card = f"""<section id="settings-about" class="card section" data-live aria-labelledby="about-title">
              <h2 id="about-title">About</h2><dl>
              <dt>Windows agent version</dt><dd>{agent_build}</dd><p class="time-note">{build_hint}</p>
              <dt>Dashboard version</dt><dd>{dashboard_build}</dd>
              <dt>Last verified deployment</dt><dd>{deployed_at}</dd></dl></section>"""
        admin_link = ""
        if not token and not confirm and (profile_admin or profile_admin_link):
            target = profile_admin_link + "/admin/profiles" if profile_admin_link else "/admin/profiles"
            referrer = ' referrerpolicy="origin"' if profile_admin_link else ""
            admin_link = f'<section class="card section"><h2>Profile administration</h2><p class="muted">Edit profiles and manage player access.</p><a href="{esc(target)}"{referrer}>Open Profile Admin</a></section>'
        notification_card = NOTIFICATION_SETTINGS if notifications and not token and not confirm else ""
        main = f"""{notification_card}{admin_link}{preference_card}<section class="card section"><h2>{label}</h2><div id="settings-status" data-live><p>{esc(agent_status)}</p>
          <p class="muted">{esc(checked)}</p></div>{pairing}</section>{about_card}"""
    heading = "Gaming PC" if view == "home" else PREVIEW_VIEWS[view]
    mode = "Private · Home Remote controls"
    footer = "Play and FACEIT actions need a current Home Agent and permission on the Windows PC."
    live_job = "" if token or confirm else render_active_job(active, fresh, now)
    receipts = "" if token or confirm else '<div id="inline-receipts" hidden>' + "".join(
        f'<span data-receipt="{esc(job_id)}" data-done="{str(done).lower()}"'
        f'{(" data-claimed=true" if job_id in data["claimed_receipts"] else "")}>{esc(label)}</span>'
        for job_id, label, done in data["receipts"] if job_id in receipt_ids
    ) + "</div>"
    notice_view = f'<p class="notice" role="status">{esc(notice)}</p>' if notice else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
    <title>Cafe Home Remote · Controls</title>{HOME_REMOTE_HEAD}{refresh}{'<script src="/notification-settings.js" defer></script>' if notifications and view == 'settings' and not token and not confirm else ''}<style>{PREVIEW_STYLE}</style></head>
    <body data-refresh="{refresh_seconds}"><div class="shell"><nav class="sidebar" aria-label="Home Remote navigation"><strong>Cafe Home Remote</strong>{nav}</nav>
    <main><div class="top"><span class="eyebrow">{mode}</span>
    <div class="links"><a href="/?view={view}">Refresh status</a></div></div>
    <h1>{heading}</h1>{notice_view}<p class="notice" id="refresh-offline" role="status" hidden>Dashboard refresh is unavailable. The status below may be out of date. Check Tailscale and try Refresh status.</p>{live_job}{status_slot("stop")}{main}{receipts}<footer id="snapshot-time" data-live>Snapshot at {preview_time(data["now"])}. {footer}</footer></main>
    <aside class="rail card" id="agent-rail" data-live aria-labelledby="agent-title">{agent_card}</aside>
    </div><nav class="mobile-nav" aria-label="Home Remote navigation">{nav}</nav></body></html>"""


STARTER_TOPOLOGY_REASONS = frozenset({
    "verified", "not_checked", "invalid_configuration", "invalid_origin", "same_port_funnel",
    "same_port_foreground", "https_listener_mismatch", "web_route_mismatch", "proxy_mismatch",
    "inspection_unavailable", "response_too_large", "invalid_response", "deadline",
})


def classify_private_starter_serve(configuration, origin, loopback_port):
    """Closed reason for the existing ordinary background Serve HTTPS policy."""
    if not isinstance(configuration, dict) or type(loopback_port) is not int or not 1 <= loopback_port <= 65535:
        return "invalid_configuration"
    try:
        url = urlsplit(origin)
        if url.scheme != "https" or not url.hostname or url.path or url.query or url.fragment or url.username:
            return "invalid_origin"
        https_port = url.port or 443
    except (ValueError, TypeError):
        return "invalid_origin"
    port_key = str(https_port)
    endpoint = f"{url.hostname}:{https_port}"
    tcp = configuration.get("TCP")
    web = configuration.get("Web")
    funnel = configuration.get("AllowFunnel", {})
    foreground = configuration.get("Foreground", {})
    if not all(isinstance(row, dict) for row in (tcp, web, funnel, foreground)):
        return "invalid_configuration"
    if any(not isinstance(key, str) for table in (tcp, web, funnel, foreground) for key in table):
        return "invalid_configuration"
    if any(type(value) is not bool for value in funnel.values()):
        return "invalid_configuration"
    # Same-port public aliases or unrecognized foreground competition cannot
    # prove privacy. Unrelated ports are untouched.
    if any(value and name.rsplit(":", 1)[-1] == port_key for name, value in funnel.items()):
        return "same_port_funnel"
    for session in foreground.values():
        if not isinstance(session, dict):
            return "invalid_configuration"
        for name in ("TCP", "Web", "AllowFunnel"):
            table = session.get(name, {})
            if not isinstance(table, dict) or any(not isinstance(key, str) for key in table):
                return "invalid_configuration"
            if any(key.rsplit(":", 1)[-1] == port_key for key in table):
                return "same_port_foreground"
    if tcp.get(port_key) != {"HTTPS": True}:
        return "https_listener_mismatch"
    if set(key for key in web if key.rsplit(":", 1)[-1] == port_key) != {endpoint}:
        return "web_route_mismatch"
    site = web.get(endpoint)
    proxy = {"Proxy": f"http://127.0.0.1:{loopback_port}"}
    proxy_localhost = {"Proxy": f"http://localhost:{loopback_port}"}
    return "verified" if site in ({"Handlers": {"/": proxy}}, {"Handlers": {"/": proxy_localhost}}) else "proxy_mismatch"


def matching_private_starter_serve(configuration, origin, loopback_port):
    """Accept one ordinary background Serve HTTPS route for this dashboard."""
    return classify_private_starter_serve(configuration, origin, loopback_port) == "verified"


def inspect_private_starter_serve(origin, loopback_port):
    """Use only the existing fixed, bounded, local read-only inspection."""
    result = {"serve": "not_checked", "funnel": "not_checked", "verified": False}
    started = time.monotonic()
    for feature in ("serve", "funnel"):
        try:
            completed = subprocess.run(
                ["/usr/bin/tailscale", feature, "status", "--json"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                check=True, timeout=0.8, env={"PATH": "/usr/bin:/bin", "LANG": "C"}
            )
            if len(completed.stdout) > 131072:
                reason = "response_too_large"
            else:
                try:
                    reason = classify_private_starter_serve(json.loads(completed.stdout), origin, loopback_port)
                except (ValueError, TypeError, RecursionError):
                    reason = "invalid_response"
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            reason = "inspection_unavailable"
        if reason not in STARTER_TOPOLOGY_REASONS:
            reason = "invalid_response"
        if reason == "verified" and time.monotonic() - started >= 2.0:
            reason = "deadline"
        result[feature] = reason
        if reason != "verified":
            return result
    result["verified"] = True
    return result


def verify_private_starter_serve(origin, loopback_port):
    """No caller-supplied command or path, discovery, mutation, or config contents."""
    return inspect_private_starter_serve(origin, loopback_port)["verified"]



# Profile administration is private-only and independently provisioned. The
# existing deployment copies this file atomically; no new public/TCP admin route.
PROFILE_ADMIN_LIMIT = 4 * 1024 * 1024
PROFILE_ADMIN_FORM_LIMIT = 12 * 1024 * 1024
PROFILE_ADMIN_ROOT = "/run/cafelauncher-profile-admin"
PROFILE_ADMIN_SOCKET = PROFILE_ADMIN_ROOT + "/admin.sock"

# Dedicated admin is a distinct HTTPS port on the same private Tailscale
# hostname; it must never share the existing Home or public editor origin.
PROFILE_ADMIN_HTTPS_PORT = 9444
PROFILE_ADMIN_LOOPBACK_PORT = 8766


def profile_admin_dedicated_origin(value, home_origin):
    def private(origin):
        parsed = urlsplit(origin)
        if (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".ts.net")
                or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
                or parsed.netloc != parsed.hostname + (f":{parsed.port}" if parsed.port else "")):
            raise ValueError("Invalid private Profile Admin origin")
        return parsed
    admin, home = private(value), private(home_origin)
    if admin.port != PROFILE_ADMIN_HTTPS_PORT or admin.hostname != home.hostname or admin.port == home.port:
        raise ValueError("Invalid dedicated Profile Admin origin")
    return value



def profile_admin_json(raw):
    def unique(pairs):
        output = {}
        for key, value in pairs:
            if key in output:
                raise ValueError("duplicate JSON")
            output[key] = value
        return output
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid JSON")))



# Exact V1 wire allowlist. Backend validation remains authoritative; this copy
# is a presentation boundary, so an unexpected field is never rendered at all.
PROFILE_ADMIN_CFG = dict(zip(PLAY_PROFILES, ("fab.cfg","arli.cfg","brile.cfg","arml.cfg","oli.cfg","prov.cfg")))
PROFILE_ADMIN_INTS = {"PointerSpeed":(1,20),"LogitechDPI":(100,25600),"Width":(640,7680),
    "Height":(480,4320),"RefreshHz":(30,600),"Vibrance":(0,100),"Hue":(-1,359)}
PROFILE_ADMIN_BOOLS = {"DisableAcceleration","ApplyNvidia","LaunchApps","LaunchWebsiteEnabled"}
PROFILE_ADMIN_FIELDS = set(PROFILE_ADMIN_INTS) | PROFILE_ADMIN_BOOLS | {
    "SchemaVersion","ProfileName","ScalingMode","VoicePushToTalkKey","CfgDownloadUrl","LaunchWebsiteUrl"}
PROFILE_ADMIN_GRAPHICS_ENUMS = {"AspectRatioMode":(0,1,2),"Fullscreen":(0,1),"MSAASamples":(0,2,4,8,16),
    "ShadowQuality":(0,1,2,3),"DynamicShadows":(0,1),"TextureDetail":(0,1,2,3),
    "ShaderQuality":(0,1,2),"ParticleDetail":(0,1,2,3),"AmbientOcclusion":(0,1,2,3),
    "HDRDetail":(-1,0,1,2,3),"NvidiaReflex":(0,1,2),"TextureFiltering":(0,1,2,3,4,5),
    "FSRDetail":(0,1,2,3,4),"VSync":(0,1),"CMAA":(0,1)}


def profile_admin_hex(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def profile_admin_utc(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", value):
        raise OSError("Invalid Profile Admin receipt time")
    try:
        return datetime.fromisoformat(value.replace("Z","+00:00"))
    except ValueError as exc:
        raise OSError("Invalid Profile Admin receipt time") from exc


def profile_admin_digest(profile, graphics, cfg):
    return hashlib.sha256(json.dumps({"profile":profile,"graphics":graphics,"cfg":cfg},
        ensure_ascii=False, separators=(",",":"), sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()


def profile_admin_validate_bundle(name, bundle):
    if (set(bundle) != {"profile","graphics","cfg","revision","baseDigest","createdUtc"} or
            type(bundle["revision"]) is not int or not 1 <= bundle["revision"] < 10**15 or
            not profile_admin_hex(bundle["baseDigest"])):
        raise OSError("Invalid Profile Admin bundle")
    profile_admin_utc(bundle["createdUtc"])
    profile, graphics, cfg = (bundle[k] for k in ("profile","graphics","cfg"))
    if (not isinstance(profile, dict) or set(profile) != PROFILE_ADMIN_FIELDS or
            profile["ProfileName"] != name or type(profile["SchemaVersion"]) is not int or profile["SchemaVersion"] != 1 or
            any(type(profile[k]) is not bool for k in PROFILE_ADMIN_BOOLS) or
            any(type(profile[k]) is not int or not lo <= profile[k] <= hi for k,(lo,hi) in PROFILE_ADMIN_INTS.items()) or
            type(profile["ScalingMode"]) is not int or profile["ScalingMode"] not in (2,3,5) or
            profile["CfgDownloadUrl"] != "/v1/cfg/" + PROFILE_ADMIN_CFG[name] or
            not isinstance(profile["VoicePushToTalkKey"], str) or
            (profile["VoicePushToTalkKey"] and not re.fullmatch(r"(?:[A-Z]|[0-9]|F(?:[1-9]|1[0-2])|MOUSE[1-5]|CAPSLOCK|ALT|SHIFT|CTRL|SPACE|TAB)", profile["VoicePushToTalkKey"])) or
            not isinstance(profile["LaunchWebsiteUrl"], str) or
            not 0 < len(profile["LaunchWebsiteUrl"]) <= 2048 or
            any(ord(ch)<32 or ord(ch)==127 for ch in profile["LaunchWebsiteUrl"])):
        raise OSError("Invalid Profile Admin profile")
    try:
        url = urlsplit(profile["LaunchWebsiteUrl"])
        if url.scheme not in ("http","https") or not url.hostname or url.username is not None or url.password is not None:
            raise ValueError("Invalid URL")
        _ = url.port
    except ValueError as exc:
        raise OSError("Invalid Profile Admin profile") from exc
    if (not isinstance(graphics, dict) or set(graphics) != {"SchemaVersion","ProfileName","DisplayPolicy","RefreshPolicy","ScalingMode","Settings"} or
            graphics["ProfileName"] != name or type(graphics["SchemaVersion"]) is not int or graphics["SchemaVersion"] != 1 or
            graphics["DisplayPolicy"] != "ApplyPreset" or graphics["RefreshPolicy"] not in ("Highest","Exact") or
            type(graphics["ScalingMode"]) is not int or graphics["ScalingMode"] not in (2,3,5) or not isinstance(graphics["Settings"],dict)):
        raise OSError("Invalid Profile Admin graphics")
    settings = graphics["Settings"]
    required = set(PROFILE_ADMIN_GRAPHICS_ENUMS) | {"Width","Height"}
    ranges = {"Width":(640,7680),"Height":(480,4320),"RefreshHz":(24,600)}
    if (not required <= set(settings) <= required | {"RefreshHz"} or
            (graphics["RefreshPolicy"] == "Exact" and "RefreshHz" not in settings) or
            any(type(settings[k]) is not int or settings[k] not in allowed for k,allowed in PROFILE_ADMIN_GRAPHICS_ENUMS.items()) or
            any(k in settings and (type(settings[k]) is not int or not lo <= settings[k] <= hi) for k,(lo,hi) in ranges.items())):
        raise OSError("Invalid Profile Admin graphics")
    if (not isinstance(cfg,str) or "\0" in cfg or len(cfg.encode("utf-8")) > 2*1024*1024 or
            not hmac.compare_digest(profile_admin_digest(profile,graphics,cfg), bundle["baseDigest"])):
        raise OSError("Invalid Profile Admin digest")


# Closed diagnostics are disclosed only after the existing owner/origin/topology
# gate, never include exception text, peer identity, filesystem paths, or payload.
PROFILE_ADMIN_DIAGNOSTICS = frozenset({
    "endpoint-stat", "endpoint-permissions", "request-format", "socket-open",
    "socket-connect", "peer-credentials", "peer-mismatch", "socket-send",
    "socket-read", "response-timeout", "response-framing", "response-json",
    "response-envelope", "response-validation", "backend-rejected", "profile-list",
    "query", "render", "rpc-unavailable", "unknown",
})


class ProfileAdminFailure(OSError):
    def __init__(self, category):
        self.category = category if category in PROFILE_ADMIN_DIAGNOSTICS else "unknown"
        super().__init__("Profile administration unavailable.")


class ProfileAdminRejection(ValueError):
    category = "backend-rejected"

    def __init__(self):
        super().__init__("Profile Admin rejected operation; reload current data before another attempt.")


@contextmanager
def profile_admin_stage(category, *, timeout_category=None):
    try:
        yield
    except (ProfileAdminFailure, ProfileAdminRejection):
        raise
    except TimeoutError:
        raise ProfileAdminFailure(timeout_category or category) from None
    except (OSError, ValueError, TypeError, RecursionError, struct.error):
        raise ProfileAdminFailure(category) from None


def profile_admin_diagnostic(error):
    category = error.category if isinstance(error, (ProfileAdminFailure, ProfileAdminRejection)) else "unknown"
    return (("X-Cafe-Profile-Admin-Diagnostic",
             category if category in PROFILE_ADMIN_DIAGNOSTICS else "unknown"),)


class ProfileAdmin:
    """Fixed local client; no secret, arbitrary path, URL, or HTTP fallback."""
    def __init__(self, public_origin, peer_uid, *, clock=time.monotonic, call=None):
        u = urlsplit(public_origin)
        if (u.scheme != "https" or not u.hostname or u.username or u.password
                or u.path or u.query or u.fragment
                or u.netloc != u.hostname + (f":{u.port}" if u.port else "")
                or type(peer_uid) is not int or peer_uid <= 0):
            raise ValueError("Invalid Profile Admin provision")
        self.public_origin, self.peer_uid, self.clock = public_origin, peer_uid, clock
        self.pending = {}
        self.call = call or self._rpc

    def csrf(self, profile, op):
        now = self.clock()
        self.pending = {k: v for k, v in self.pending.items() if v[2] > now}
        if len(self.pending) >= 128:
            raise ValueError("Too many forms")
        token = secrets.token_urlsafe(32)
        self.pending[token] = (profile, op, now + 300)
        return token

    def consume(self, token, profile, op):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ValueError("Invalid form")
        v = self.pending.get(token)
        if v is None or v[:2] != (profile, op) or v[2] <= self.clock():
            raise ValueError("Invalid form")
        del self.pending[token]

    def _rpc(self, request):
        # Directory is root/backend-owned and not writable by other users; socket is
        # externally provisioned with least-privilege ACL. Peer check is mandatory.
        with profile_admin_stage("endpoint-stat"):
            root = os.stat(PROFILE_ADMIN_ROOT, follow_symlinks=False)
            node = os.stat(PROFILE_ADMIN_SOCKET, follow_symlinks=False)
        if (not stat.S_ISDIR(root.st_mode) or root.st_uid not in (0, self.peer_uid) or root.st_mode & 0o022
                or not stat.S_ISSOCK(node.st_mode) or node.st_mode & 0o007
                or node.st_uid != self.peer_uid):
            raise ProfileAdminFailure("endpoint-permissions")
        with profile_admin_stage("request-format"):
            data = json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            if len(data) > PROFILE_ADMIN_LIMIT:
                raise ValueError("Request too large")
        with profile_admin_stage("socket-open"):
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        with listener as sock:
            with profile_admin_stage("socket-connect", timeout_category="response-timeout"):
                sock.settimeout(2)
                sock.connect(PROFILE_ADMIN_SOCKET)
            with profile_admin_stage("peer-credentials"):
                pid, uid, gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            if uid != self.peer_uid or pid <= 0:
                raise ProfileAdminFailure("peer-mismatch")
            with profile_admin_stage("socket-send", timeout_category="response-timeout"):
                sock.sendall(data + b"\n")
                # One request/one bounded response. Read until EOF to reject trailing bytes.
                sock.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 2
            chunks = bytearray()
            with profile_admin_stage("socket-read", timeout_category="response-timeout"):
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Profile Admin deadline")
                    sock.settimeout(remaining)
                    part = sock.recv(min(65536, PROFILE_ADMIN_LIMIT + 2 - len(chunks)))
                    if not part:
                        break
                    chunks.extend(part)
                    if len(chunks) > PROFILE_ADMIN_LIMIT + 1:
                        raise ProfileAdminFailure("response-framing")
            if not chunks.endswith(b"\n") or chunks.count(b"\n") != 1:
                raise ProfileAdminFailure("response-framing")
            with profile_admin_stage("response-json"):
                return profile_admin_json(bytes(chunks[:-1]))

    def request(self, op, **fields):
        expected = {
            "list": set(), "get": {"profileName"},
            "save": {"profileName","requestId","expectedRevision","baseDigest","profile","graphics","cfg"},
            "issue-reset": {"profileName","requestId"}, "cancel-reset": {"profileName","requestId"},
        }
        if op not in expected or set(fields) != expected[op]:
            raise ValueError("Invalid operation")
        if "profileName" in fields and fields["profileName"] not in PLAY_PROFILES:
            raise ValueError("Invalid profile")
        with profile_admin_stage("rpc-unavailable"):
            result = self.call({"op": op, **fields})
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise ProfileAdminFailure("response-envelope")
        if result["ok"] and set(result) == {"ok","data"} and isinstance(result["data"], dict):
            data = result["data"]
            with profile_admin_stage("response-validation"):
                self.validate_response(op, fields, data)
            return data
        if not result["ok"] and set(result) == {"ok","error"} and isinstance(result["error"], str) and result["error"] in {
                "revision_conflict","invalid_profile","invalid_graphics","invalid_cfg","invalid_request",
                "already_used","not_found","rate_limited","unavailable","conflict"}:
            raise ProfileAdminRejection()
        raise ProfileAdminFailure("response-envelope")

    def validate_response(self, op, fields, data):
        if op == "list":
            if set(data) != {"profiles"}:
                raise OSError("Invalid profile list response")
            return
        if op == "get":
            profile_admin_validate_bundle(fields["profileName"], data)
            return
        if (data.get("profileName") != fields["profileName"] or data.get("requestId") != fields["requestId"]):
            raise OSError("Mismatched Profile Admin receipt")
        if op == "save":
            if (set(data) != {"profileName","requestId","expectedRevision","baseDigest","revision","savedBaseDigest","createdUtc","unchanged"} or
                    type(data["expectedRevision"]) is not int or data["expectedRevision"] != fields["expectedRevision"] or
                    data["baseDigest"] != fields["baseDigest"] or type(data["unchanged"]) is not bool or
                    type(data["revision"]) is not int or data["revision"] != fields["expectedRevision"] + (0 if data["unchanged"] else 1) or
                    not profile_admin_hex(data["savedBaseDigest"]) or
                    ((data["savedBaseDigest"] == fields["baseDigest"]) != data["unchanged"])):
                raise OSError("Mismatched Profile Admin save receipt")
            profile_admin_utc(data["createdUtc"])
        elif op == "issue-reset":
            if set(data) != {"profileName","requestId","resetUrl","expiresUtc"}:
                raise OSError("Invalid Profile Admin reset receipt")
            self.reset_url(data["resetUrl"])
            expires = profile_admin_utc(data["expiresUtc"])
            now = datetime.now(timezone.utc)
            if not now < expires <= now + timedelta(seconds=905):
                raise OSError("Expired Profile Admin reset receipt")
        elif op == "cancel-reset":
            if set(data) != {"profileName","requestId","revoked"} or data["revoked"] is not True:
                raise OSError("Unconfirmed Profile Admin reset cancellation")
        else:
            raise OSError("Invalid Profile Admin operation")

    def reset_url(self, value):
        if not isinstance(value, str):
            raise OSError("Invalid reset receipt")
        prefix = self.public_origin + "/profile-reset#"
        if not value.startswith(prefix) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value[len(prefix):]):
            raise OSError("Invalid reset receipt")
        return value


def render_profile_admin(admin, *, profile=None, notice="", reset_url=None):
    esc = html.escape
    cards = []
    if profile is None:
        data = admin.request("list")
        rows = data.get("profiles")
        if not isinstance(rows, list) or len(rows) > len(PLAY_PROFILES):
            raise ProfileAdminFailure("profile-list")
        seen = set()
        for item in rows:
            if (not isinstance(item, dict) or set(item) != {"name","passwordConfigured","resetPending"}
                    or item["name"] not in PLAY_PROFILES or item["name"] in seen
                    or type(item["passwordConfigured"]) is not bool or type(item["resetPending"]) is not bool):
                raise ProfileAdminFailure("profile-list")
            name = item["name"]
            seen.add(name)
            state = "Password configured" if item["passwordConfigured"] else "No password configured"
            reset = " · Reset pending" if item["resetPending"] else ""
            cards.append(f'<section><h2>{esc(name)}</h2><p>{state}{reset}</p><a href="/admin/profiles?profile={esc(name)}">Edit profile and access</a></section>')
    else:
        bundle = admin.request("get", profileName=profile)
        revision, digest = bundle.get("revision"), bundle.get("baseDigest")
        if (type(revision) is not int or revision < 0 or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or not isinstance(bundle.get("profile"), dict) or bundle["profile"].get("ProfileName") != profile
                or not isinstance(bundle.get("graphics"), dict) or bundle["graphics"].get("ProfileName") != profile
                or not isinstance(bundle.get("cfg"), str)):
            raise OSError("Invalid profile bundle")
        def token(op):
            return f'<input type="hidden" name="csrf" value="{admin.csrf(profile, op)}"><input type="hidden" name="profile" value="{esc(profile)}">'
        # Keep the loaded bundle exact and use backend normalizers; values rendered as text.
        fields = "".join(f'<label for="{k}">{title}</label><textarea id="{k}" name="{k}" rows="12" spellcheck="false">{esc(json.dumps(bundle[src], ensure_ascii=False, indent=2))}</textarea>'
                         for k,src,title in (("profileData","profile","Profile settings"), ("graphics","graphics","CS2 graphics")))
        fields += f'<label for="cfg">CS2 CFG</label><textarea id="cfg" name="cfg" rows="12" spellcheck="false">{esc(bundle["cfg"])}</textarea><label><input type="checkbox" name="changeCfg" value="yes"> Also replace CFG text (otherwise original bytes are preserved)</label>'
        cards.append(f'<section><h2>{esc(profile)} · Revision {revision}</h2><form method="post" action="/admin/profiles/save">{token("save")}<input type="hidden" name="revision" value="{revision}"><input type="hidden" name="baseDigest" value="{digest}">{fields}<button type="submit">Save profile (no PC action)</button></form></section>')
        cards.append(f'<section><h2>Player access</h2><p>Issue a new one-use reset link. This cancels any unused previous link. The current password changes only when the player redeems the new link.</p><form method="post" action="/admin/profiles/issue-reset">{token("issue-reset")}<button type="submit">Generate reset link</button></form><form method="post" action="/admin/profiles/cancel-reset">{token("cancel-reset")}<button type="submit">Cancel unused reset link</button></form></section>')
    if reset_url is not None:
        cards.insert(0, f'<section><h2>Copy this link now</h2><p>Share privately with the intended player; it is not sent automatically.</p><label for="reset-link">One-use reset link</label><textarea id="reset-link" readonly rows="3">{esc(reset_url)}</textarea></section>')
    message = f'<p role="status">{esc(notice)}</p>' if notice else ""
    home_settings = esc(getattr(admin, "home_origin", "") + "/?view=settings")
    return f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Profile Admin</title><style>body{{font:16px system-ui;background:#0c1423;color:#edf3ff;max-width:56rem;margin:0 auto;padding:1rem}}a{{color:#9bbdff}}section{{background:#152138;padding:1rem;margin:1rem 0;border-radius:.6rem}}label,textarea{{display:block;margin:.7rem 0}}textarea{{width:100%;box-sizing:border-box;background:#111b2d;color:#fff;padding:.5rem}}button{{font:inherit;padding:.6rem;margin:.4rem 0}}a:focus,button:focus,textarea:focus{{outline:3px solid #9bbdff}}</style></head><body><a href="{home_settings}">Home Remote Settings</a> · <a href="/admin/profiles">All profiles</a><h1>Private Profile Admin</h1>{message}{"".join(cards)}</body></html>'


# Notification texts are derived only from closed terminal enums, never agent data.
def notification_job_message(action, outcome):
    label = ({**ACTIONS, **PLAY_ACTIONS, **SESSION_ACTIONS, **CENTER_ACTIONS}).get(action)
    if label is None:
        return None
    if outcome in {"completed", "center_confirmed", "center_checked", "cs2_closed",
                   "cs2_already_closed", "cs2_ended", "detected", "detected_steam"}:
        kind = "action_success"
    elif outcome in {"interrupted", "unknown_result", "shutdown_unconfirmed", "cs2_close_unconfirmed",
                     "launch_requested", "shutdown_requested"}:
        kind = "action_unknown"
    elif outcome in {"partial", "skipped", "blocked_cs2", "not_ready", "failed", "expired", "canceled",
                     "not_found", "detected_no_steam", "center_deferred", "center_failed", "shutdown_rejected",
                     "shutdown_cs2_unverified", "cs2_target_changed", "cs2_target_unverified", "cs2_access_denied"}:
        kind = "action_failure"
    else:
        return None
    # A request acknowledgment is not terminal proof of the requested physical effect.
    state = PREVIEW_JOB_STATES.get(outcome, CENTER_RESULTS.get(outcome, ("Outcome unverified",))[0])
    if outcome in ("shutdown_requested", "launch_requested"):
        state += " · completion not verified"
    return kind, "Cafe Remote", label + ": " + state + ". Tap for details."


NOTIFICATION_SETTINGS = """<section class="card section" id="notification-settings">
<h2>Phone notifications</h2><p class="muted">Optional alerts on this device. On iPhone, open your Cafe Remote Home Screen app.</p>
<label for="notification-mode">Action results</label>
<select id="notification-mode"><option value="all">All results</option><option value="action-failures">Failures and uncertain outcomes only</option></select>
<label><input type="checkbox" id="notification-health"> Backend health alerts</label>
<div class="actions"><button type="button" id="notification-enable">Enable notifications / save preferences</button>
<button type="button" id="notification-test" disabled>Send test</button>
<button type="button" id="notification-disable" disabled>Disable on this device</button></div>
<p id="notification-status" role="status" class="muted">Checking notification support…</p></section>"""

NOTIFICATION_SW = r"""
self.addEventListener("push", event => {
  let notification;
  try { notification = event.data.json(); } catch { return; }
  if (!notification || typeof notification.title !== "string" ||
      typeof notification.body !== "string" || notification.title.length > 80 ||
      notification.body.length > 200) return;
  // No cache, action commands, external URL or background page requests.
  const target = notification.url === "/?view=settings" ? "/?view=settings" : "/?view=activity";
  event.waitUntil(self.registration.showNotification(notification.title,
      {body: notification.body, icon: "/home-remote-icon-192.png", data: {target},
       tag: typeof notification.tag === "string" ? notification.tag.slice(0, 100) : undefined}));
});
self.addEventListener("notificationclick", event => {
  event.notification.close();
  const path = event.notification.data?.target === "/?view=settings" ? "/?view=settings" : "/?view=activity";
  const target = new URL(path, self.location.origin);
  event.waitUntil(clients.matchAll({type: "window", includeUncontrolled: true}).then(async windows => {
    const existing = windows.find(client => client.url === target.href);
    if (existing) return existing.focus();
    return clients.openWindow(target.href);
  }));
});
"""

NOTIFICATION_JS = r"""
(() => {
  const panel = document.getElementById("notification-settings");
  if (!panel) return;
  const byId = id => document.getElementById("notification-" + id);
  const status = byId("status"), enable = byId("enable"), test = byId("test"), disable = byId("disable");
  const mode = byId("mode"), health = byId("health");
  const key = "cafe-notification-device-v1";
  const readDevice = () => localStorage.getItem(key) || "";
  const token = () => Array.from(crypto.getRandomValues(new Uint8Array(24)),
    b => b.toString(16).padStart(2, "0")).join("");
  const request = async (name, args) => {
    const response = await fetch("/notifications/" + name, {
      method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
      headers: {"Content-Type":"application/x-www-form-urlencoded","X-Cafe-Notification-Intent":"1"},
      body: new URLSearchParams({id:token(), ...args})
    });
    if (!response.ok) throw new Error("Notification request failed");
    return response.json();
  };
  function state(text, active = false) {
    status.textContent = text;
    test.disabled = !active; disable.disabled = !active;
  }
  let config;
  async function run(fn) {
    enable.disabled = test.disabled = disable.disabled = true;
    try { await fn(); }
    catch { state("Notification change not confirmed. Retry or refresh Settings.", !!readDevice()); }
    finally { enable.disabled = false; }
  }
  const supported = window.isSecureContext && "serviceWorker" in navigator &&
      "PushManager" in window && "Notification" in window;
  if (!supported) { enable.disabled = true; state("Web Push is unavailable. Add Cafe Remote to the Home Screen and reopen it."); return; }
  enable.disabled = true;
  fetch("/notifications/config", {credentials:"same-origin", cache:"no-store", redirect:"error"})
    .then(response => {if (!response.ok) throw new Error(); return response.json();})
    .then(async data => {
      config = data;
      const current = readDevice();
      if (!current) { state("Notifications off on this device."); return; }
      const result = await request("status", {device:current});
      if (!result.subscription || !result.subscription.enabled) { localStorage.removeItem(key); state("Notifications off on this device."); return; }
      mode.value = result.subscription.mode; health.checked = result.subscription.health;
      state(Notification.permission === "granted" ? "Notifications enabled." : "Notifications blocked by browser settings.", true);
    }).catch(() => state("Notification status unavailable."))
    .finally(() => { enable.disabled = !config; });
  enable.addEventListener("click", () => {
    // Must request permission directly from this gesture (iOS).
    const permission = Notification.requestPermission();
    run(async () => {
      if (await permission !== "granted") { state("Allow notifications in device settings first.", !!readDevice()); return; }
      const reg = await navigator.serviceWorker.register("/notification-sw.js", {scope:"/"});
      await navigator.serviceWorker.ready;
      const raw = config.public_key.replace(/-/g, "+").replace(/_/g, "/");
      const publicKey = Uint8Array.from(atob(raw.padEnd(Math.ceil(raw.length/4)*4, "=")), c => c.charCodeAt(0));
      const current = await reg.pushManager.getSubscription() ||
        await reg.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:publicKey});
      const value = current.toJSON();
      const result = await request("subscribe", {endpoint:value.endpoint, p256dh:value.keys.p256dh,
        auth:value.keys.auth,mode:mode.value,health:health.checked?"1":"0"});
      localStorage.setItem(key, result.subscription_id);
      state("Notifications enabled.", true);
    });
  });
  test.addEventListener("click", () => run(async () => {
    await request("test", {device:readDevice()});
    state("Test queued. Check your phone.", true);
  }));
  disable.addEventListener("click", () => run(async () => {
    await request("unsubscribe", {device:readDevice()});
    localStorage.removeItem(key);
    // Server already removed this device; browser cleanup is best-effort.
    try {
      const reg = await navigator.serviceWorker.getRegistration("/");
      const subscription = await reg?.pushManager.getSubscription();
      await subscription?.unsubscribe();
    } catch {}
    state("Notifications disabled.");
  }));
})();
"""


def load_notification_store():
    # The ordinary dashboard updater stages only dashboard.py. Default off and
    # explicit optional module; incomplete deployment cannot break Home Remote.
    if os.environ.get("CAFE_HOME_NOTIFICATIONS_ENABLED") != "1":
        return None, None
    try:
        public_key = os.environ["CAFE_HOME_NOTIFICATION_PUBLIC_KEY"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{87}", public_key):
            raise ValueError("Invalid public key")
        path = Path(__file__).resolve().with_name("notification_delivery.py")
        spec = importlib.util.spec_from_file_location("notification_delivery", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        if module.NOTIFICATION_API_VERSION != 1:
            raise ValueError("Unsupported notification module")
        return module.NotificationStore(os.environ["CAFE_HOME_NOTIFICATION_DB"], timeout=0), public_key
    except Exception:
        logging.warning("Optional notification module unavailable; Home Remote remains enabled.")
        return None, None


class HomeHTTPServer(HTTPServer):
    def service_actions(self):
        remote = getattr(self, "remote", None)
        now = time.monotonic()
        if remote is not None and remote.notification_store is not None and now >= getattr(self, "_next_notification_drain", 0):
            self._next_notification_drain = now + 2
            remote.drain_notifications()


class Handler(BaseHTTPRequestHandler):
    # Loopback-only origin behind Serve. Tailscale itself injects this identity header.
    server_version = "CafeHome"
    sys_version = ""
    timeout = 5

    def log_message(self, *_):
        pass

    def owner(self):
        return self.headers.get_all("Tailscale-User-Login", []) == [self.server.owner]

    def private_starter_origin(self):
        return self.owner() and self.headers.get_all("Host", []) == [urlsplit(self.server.origin).netloc]

    def local_starter_route_verified(self):
        inspect = getattr(self.server, "verify_starter_serve", verify_private_starter_serve)
        return inspect(self.server.origin, self.server.server_port)

    def send(self, status, body, content_type="text/plain; charset=utf-8", *, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                         "script-src 'self'; connect-src 'self'; img-src 'self'; manifest-src 'self'; "
                         "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Cache-Control", "no-store")
        # no-referrer can send Origin: null on same-origin HTML form POSTs.
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, destination="/"):
        self.send_response(303)
        self.send_header("Location", destination)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def page(self, notice="", token="", status=200, *, view="home", confirm=""):
        remote = self.server.remote
        remote.cleanup()
        remote.status()  # Persist a completed wake check as the original owner page did.
        deployment_source = getattr(self.server, "deployment_info", None)
        deployment = deployment_source.read() if deployment_source and view == "settings" and not token and not confirm else None
        # A normal page load never includes completed job IDs. A tab asks about
        # only the bounded set of receipts from buttons it submitted itself.
        requested = self.headers.get_all("X-Cafe-Receipts", [])
        receipt_ids = ()
        if len(requested) == 1 and len(requested[0]) <= 1040:
            ids = requested[0].split(",")
            if len(ids) <= 16 and all(re.fullmatch(r"(?:[A-Za-z0-9_-]{24,64}|wake:[0-9]{1,16})", key) for key in ids):
                receipt_ids = frozenset(ids)
        self.send(status, render_dashboard(remote, view, notice=notice, token=token, confirm=confirm,
                                           deployment=deployment, receipt_ids=receipt_ids,
                                           profile_admin=getattr(self.server, "profile_admin", None) is not None,
                                           profile_admin_link=getattr(self.server, "profile_admin_link", ""),
                                           notifications=self.notifications_available()), "text/html; charset=utf-8")

    def profile_admin_get_fetch_allowed(self, fetch_site):
        return fetch_site in ([], ["same-origin"], ["none"])

    def profile_admin_access(self, *, mutate=False):
        admin = getattr(self.server, "profile_admin", None)
        if admin is None:
            self.send(404, "Not found.")
            return None
        fetch_site = self.headers.get_all("Sec-Fetch-Site", [])
        if (not self.private_starter_origin() or
                (mutate and (self.headers.get_all("Origin", []) != [self.server.origin] or fetch_site != ["same-origin"])) or
                (not mutate and not self.profile_admin_get_fetch_allowed(fetch_site)) or
                not self.local_starter_route_verified()):
            self.send(403, "Owner-only private route required.")
            return None
        return admin

    def profile_admin_get(self):
        admin = self.profile_admin_access()
        if admin is None:
            return
        try:
            with profile_admin_stage("query"):
                path = urlsplit(self.path)
                if path.path != "/admin/profiles":
                    return self.send(404, "Not found.")
                # Python 3.10 strict parsing raises on an empty query; the list route
                # has no fields. Keep blank values for nonempty queries so an unknown
                # or blank profile selector is rejected, not interpreted as the list.
                query = parse_qs(path.query, keep_blank_values=True, strict_parsing=True, max_num_fields=1, errors="strict") if path.query else {}
                if query and (set(query) != {"profile"} or len(query["profile"]) != 1 or query["profile"][0] not in PLAY_PROFILES):
                    raise ValueError("Invalid profile")
            with profile_admin_stage("render"):
                body = render_profile_admin(admin, profile=query["profile"][0] if query else None)
        except (ValueError, OSError, TimeoutError, RecursionError, TypeError) as error:
            return self.send(503, "Profile administration unavailable. Reload later.",
                             headers=profile_admin_diagnostic(error))
        return self.send(200, body, "text/html; charset=utf-8")

    def profile_admin_post(self):
        admin = self.profile_admin_access(mutate=True)
        if admin is None:
            return
        try:
            op = self.path.removeprefix("/admin/profiles/")
            if op not in {"save","issue-reset","cancel-reset"}:
                return self.send(404, "Not found.")
            lengths = self.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,8}", lengths[0])
                    or self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/x-www-form-urlencoded"):
                raise ValueError("Invalid form")
            length = int(lengths[0])
            if not 0 < length <= PROFILE_ADMIN_FORM_LIMIT:
                raise ValueError("Invalid length")
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete form")
            data = parse_qs(body.decode("utf-8"), keep_blank_values=True, strict_parsing=True, max_num_fields=8, errors="strict")
            required = {"csrf","profile"} | ({"revision","baseDigest","profileData","graphics","cfg"} if op=="save" else set())
            allowed_sets = (required, required | {"changeCfg"}) if op == "save" else (required,)
            if set(data) not in allowed_sets or any(len(v) != 1 for v in data.values()):
                raise ValueError("Invalid form")
            data = {k:v[0] for k,v in data.items()}
            profile = data["profile"]
            if profile not in PLAY_PROFILES:
                raise ValueError("Invalid profile")
            admin.consume(data["csrf"], profile, op)
            payload = {"profileName":profile, "requestId":secrets.token_urlsafe(32)}
            if op == "save":
                if not re.fullmatch(r"[0-9]{1,15}", data["revision"]) or not re.fullmatch(r"[0-9a-f]{64}", data["baseDigest"]):
                    raise ValueError("Invalid revision")
                profile_obj, graphics = profile_admin_json(data["profileData"]), profile_admin_json(data["graphics"])
                if not isinstance(profile_obj, dict) or not isinstance(graphics, dict):
                    raise ValueError("Invalid draft")
                if "changeCfg" in data and data["changeCfg"] != "yes":
                    raise ValueError("Invalid CFG confirmation")
                if "changeCfg" not in data:
                    current = admin.request("get", profileName=profile)
                    if (current.get("revision") != int(data["revision"]) or current.get("baseDigest") != data["baseDigest"] or not isinstance(current.get("cfg"), str)):
                        raise ValueError("Profile changed")
                    cfg = current["cfg"]
                else:
                    cfg = data["cfg"]
                payload.update(expectedRevision=int(data["revision"]), baseDigest=data["baseDigest"], profile=profile_obj, graphics=graphics, cfg=cfg)
            result = admin.request(op, **payload)
            if op == "issue-reset":
                reset_url = admin.reset_url(result.get("resetUrl"))
                # Render link as a one-time response only; no extra RPC can discard it.
                link = html.escape(reset_url)
                return self.send(200, f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Copy reset link</title><h1>Copy this one-use reset link now</h1><p>Share privately with the intended player. No automatic message is sent.</p><textarea readonly rows="5" cols="40">{link}</textarea><p><a href="/admin/profiles?profile={html.escape(profile)}">Done</a></p></html>', "text/html; charset=utf-8")
            return self.redirect("/admin/profiles?profile=" + profile)
        except (ValueError, OSError, TimeoutError, RecursionError, TypeError):
            # Never replay on timeout or mis-hold. One-use form remains consumed;
            # re-reading current state is a separate deliberate owner operation.
            return self.send(400, "Profile Admin operation was rejected or unconfirmed. Reload the profile and inspect current state before choosing another action. Do not retry the old submission.")

    def starter_registration_evidence(self):
        # Native read-only corroboration for a specific local transition.
        # It never creates a challenge, writes state, authenticates local
        # Windows ownership, or authorizes a controller/Starter operation.
        if not self.private_starter_origin():
            return self.send(403, "Owner-only private route required.")
        authorization = self.headers.get_all("Authorization", [])
        if len(authorization) != 1 or not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}", authorization[0]):
            return self.send(401, "Device pairing is invalid.")
        nonce = self.headers.get_all("X-Cafe-Starter-Observation-Nonce", [])
        transition = self.headers.get_all("X-Cafe-Starter-Transition-Sha256", [])
        if (len(nonce) != 1 or not re.fullmatch(r"[a-f0-9]{64}", nonce[0])
                or len(transition) != 1 or not re.fullmatch(r"[a-f0-9]{64}", transition[0])
                or self.headers.get_all("Content-Length", []) not in ([], ["0"])
                or self.headers.get_all("Transfer-Encoding", [])
                or any(self.headers.get_all(name, []) for name in (
                    "Origin", "Referer", "Sec-Fetch-Site", "Sec-Fetch-Mode",
                    "Sec-Fetch-Dest", "Sec-Fetch-User"))):
            return self.send(400, "Invalid Starter registration observation.")
        # Reject an invalid pairing before expensive topology inspection,
        # then observe it again afterwards. The final single SQL snapshot,
        # not the earlier authentication, determines the response.
        remote = self.server.remote
        token = authorization[0][7:]
        if remote.observe_starter_registration(token) is None:
            return self.send(401, "Device pairing or current registration could not be verified.")
        if not self.local_starter_route_verified():
            return self.send(409, "Private Serve verification is unavailable.")
        observation = remote.observe_starter_registration(token)
        if observation is None:
            return self.send(401, "Device pairing or current registration could not be verified.")
        registration, observed_at = observation
        payload = {"schema": 1, "kind": "starter-registration-observation",
                   "registration": registration, "nonce": nonce[0],
                   "transitionSha256": transition[0], "observedAt": observed_at,
                   "ttlSeconds": 15}
        return self.send(200, json.dumps(payload, separators=(",", ":")), "application/json")

    def notifications_available(self):
        return bool(self.private_starter_origin() and
                    getattr(self.server, "notification_topology", False) and
                    getattr(self.server, "notification_public_key", None) and
                    getattr(self.server.remote, "notification_store", None) is not None)

    def notifications_get(self):
        if not self.private_starter_origin() or self.headers.get_all("Sec-Fetch-Site", []) not in (
                [], ["same-origin"], ["none"]):
            return self.send(403, "Owner-only private route required.")
        if not self.notifications_available() or not self.local_starter_route_verified():
            return self.send(404, "Notifications unavailable.")
        if self.path == "/notification-sw.js":
            return self.send(200, NOTIFICATION_SW, "text/javascript; charset=utf-8")
        if self.path == "/notification-settings.js":
            return self.send(200, NOTIFICATION_JS, "text/javascript; charset=utf-8")
        return self.send(200, json.dumps({"public_key": self.server.notification_public_key}), "application/json")

    def notifications_post(self):
        if (not self.private_starter_origin() or
                self.headers.get_all("Origin", []) != [self.server.origin] or
                self.headers.get_all("Sec-Fetch-Site", []) != ["same-origin"] or
                self.headers.get_all("X-Cafe-Notification-Intent", []) != ["1"]):
            return self.send(403, "Owner-only same-origin notification request required.")
        if not self.notifications_available() or not self.local_starter_route_verified():
            return self.send(404, "Notifications unavailable.")
        name = self.path.removeprefix("/notifications/")
        fields = {
            "subscribe": {"id", "endpoint", "p256dh", "auth", "mode", "health"},
            "status": {"id", "device"}, "unsubscribe": {"id", "device"},
            "test": {"id", "device"}, "preferences": {"id", "device", "mode", "health"},
        }
        if name not in fields:
            return self.send(404, "Not found.")
        store = self.server.remote.notification_store
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if (self.headers.get_content_type() != "application/x-www-form-urlencoded" or
                    len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,4}", lengths[0]) or
                    not 0 < int(lengths[0]) <= 4096 or self.headers.get("Transfer-Encoding")):
                raise ValueError()
            length = int(lengths[0])
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError()
            data = parse_qs(raw.decode("utf-8"), keep_blank_values=True,
                            max_num_fields=len(fields[name]), strict_parsing=True)
            if set(data) != fields[name] or any(len(values) != 1 for values in data.values()):
                raise ValueError()
            data = {key: values[0] for key, values in data.items()}
            if name in ("subscribe", "preferences"):
                if data["mode"] not in ("all", "action-failures") or data["health"] not in ("0", "1"):
                    raise ValueError()
            self.server.remote.once(data["id"])
            if name == "subscribe":
                result = {"subscription_id": store.subscribe(data["endpoint"], data["p256dh"], data["auth"],
                                                               mode=data["mode"], health=data["health"] == "1")}
            elif name == "status":
                result = {"subscription": store.get_subscription(data["device"])}
            elif name == "unsubscribe":
                store.unsubscribe(data["device"])
                result = {"ok": True}
            elif name == "preferences":
                if not store.set_preferences(data["device"], data["mode"], data["health"] == "1"):
                    raise ValueError()
                result = {"ok": True}
            else:
                sub = store.get_subscription(data["device"])
                if not sub or not sub["enabled"]:
                    raise ValueError()
                queued = store.enqueue("test:" + data["id"], "test", "Cafe Remote",
                                       "Test notification. Tap to open Settings.",
                                       url="/?view=settings", target_id=data["device"])
                if queued != 1:
                    raise ValueError()
                result = {"ok": True}
            return self.send(200, json.dumps(result), "application/json")
        except (ValueError, TypeError, KeyError, TimeoutError):
            return self.send(400, "Invalid notification request.")
        except Exception:
            return self.send(503, "Notifications temporarily unavailable.")

    def do_GET(self):
        if self.path in ("/notifications/config", "/notification-sw.js", "/notification-settings.js"):
            return self.notifications_get()
        if self.path == "/device/starter/registration-evidence":
            return self.starter_registration_evidence()
        if self.path == "/admin/profiles" or self.path.startswith("/admin/profiles?"):
            return self.profile_admin_get()
        if not self.owner():
            return self.send(403, "Owner access required.")
        if self.path in HOME_REMOTE_ASSETS:
            mime, body = HOME_REMOTE_ASSETS[self.path]
            return self.send(200, body, mime)
        if self.path == "/home-remote.js":
            return self.send(200, HOME_REMOTE_JS, "text/javascript; charset=utf-8")
        if self.path == "/starter-topology":
            # Explicit owner-only diagnostic on the exact private HTTPS Host.
            # Never issue a Starter nonce, change state or return route details.
            if not self.private_starter_origin():
                return self.send(403, "Owner-only private route required.")
            result = inspect_private_starter_serve(self.server.origin, self.server.server_port)
            return self.send(200, json.dumps(result), "application/json")
        if self.path == "/healthz":
            self.server.remote.db.execute("SELECT 1").fetchone()
            return self.send(200, '{"status":"ok"}', "application/json",
                             headers=(("X-Cafe-Deploy-Gate", DEPLOY_GATE_VERSION),))
        path, _, query = self.path.partition("?")
        if path != "/":
            return self.send(404, "Not found.")
        view = "home" if not query else next((key for key in PREVIEW_VIEWS if query == "view=" + key), None)
        if query == "view=center&confirm=legacy-starter":
            if not self.private_starter_origin():
                return self.send(403, "Owner-only private route required.")
            return self.page(view="center", confirm="legacy-starter")
        if query in ("view=settings&confirm=pair", "view=settings&confirm=revoke"):
            return self.page(view="settings", confirm=query.split("=")[-1])
        if view is None:
            return self.send(404, "Not found.")
        return self.page(view=view)

    def read_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 2048 or self.headers.get("Transfer-Encoding"):
            raise ValueError("Invalid request body.")
        return self.rfile.read(length).decode("utf-8")

    def reject_authenticated_v2_poll(self, reason):
        # Only the authenticated exact v2 poll call sites below may emit this.
        # Keep the previous generic response body/status for older clients.
        if reason not in CENTER_POLL_REJECTION_CODES:
            reason = "poll_processing"
        note_center_report_rejection(self.server, reason)
        self.send(400, "Invalid or expired device request.",
                  headers=(("X-Cafe-Poll-Rejection", reason),))

    def reject_authenticated_starter_enrollment(self, reason):
        # Only exact paired managed-enrollment call sites use these closed
        # codes. Existing status/body remain unchanged; never disclose raw
        # request data or distinguish absent/mismatched/expired challenges.
        responses = {
            "challenge_shape": (400, "Invalid or expired device request."),
            "challenge_owner_route": (403, "Owner-only private route verification is unavailable."),
            "challenge_topology": (409, "Private Serve verification is unavailable."),
            "commit_shape": (400, "Invalid or expired device request."),
            "commit_owner_route": (403, "Owner-only private route verification is unavailable."),
            "commit_approval": (409, "Starter private route approval is invalid or expired."),
            "commit_topology": (409, "Private Serve verification is unavailable."),
            "commit_registration": (409, "An existing Starter registration must be retired before managed enrollment."),
        }
        if reason not in responses:
            return self.send(400, "Invalid or expired device request.")
        try:
            now = time.monotonic()
            last = getattr(self.server, "starter_enrollment_rejection_log", {})
            if reason not in last or now - last[reason] >= 60:
                last[reason] = now
                self.server.starter_enrollment_rejection_log = last
                logging.warning("Cafe managed Starter enrollment rejected: %s", reason)
        except Exception:
            pass  # Diagnostics must not change admission.
        status, message = responses[reason]
        return self.send(status, message, headers=(("X-Cafe-Starter-Rejection", reason),))

    def device_request(self):
        auth = self.headers.get("Authorization", "")
        enrollment = self.path == "/device/enroll"
        remote = self.server.remote
        token = auth[7:] if auth.startswith("Bearer ") else ""
        if self.path == "/device/starter/poll":
            authorized = remote.starter_authorized(token)
        elif self.path == "/device/starter/revoke":
            authorized = remote.starter_authorized(token) or (not remote.starter_managed() and remote.authorized(token))
        else:
            authorized = remote.authorized(token, enrollment)
        if not authorized:
            self.send(401, "Device pairing is invalid.")
            return
        v2_poll = self.path == "/device/v2/poll"
        if self.headers.get_content_type() != "application/json":
            if v2_poll:
                return self.reject_authenticated_v2_poll("poll_content_type")
            raise ValueError("JSON required.")
        try:
            data = json.loads(self.read_body())
        except (ValueError, TimeoutError):
            if v2_poll:
                return self.reject_authenticated_v2_poll("poll_body")
            raise
        if not isinstance(data, dict):
            if v2_poll:
                return self.reject_authenticated_v2_poll("poll_body")
            raise ValueError("Invalid request body.")
        if enrollment and not data:
            payload = {"token": remote.enroll()}
        elif self.path == "/device/starter/serve-check" and data.get("intent") == "retire-active":
            if (set(data) != {"nonce", "intent", "retirement_digest", "starter_token"}
                    or not isinstance(data.get("nonce"), str) or not re.fullmatch(r"[a-f0-9]{64}", data["nonce"])
                    or not isinstance(data.get("retirement_digest"), str) or not re.fullmatch(r"[a-f0-9]{64}", data["retirement_digest"])
                    or not isinstance(data.get("starter_token"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", data["starter_token"])):
                raise ValueError("Invalid active Starter retirement verification.")
            if not self.private_starter_origin():
                return self.send(403, "Owner-only private route verification is unavailable.")
            if not self.local_starter_route_verified():
                return self.send(409, "Private Serve verification is unavailable.")
            scope = remote.active_starter_retirement_scope(data["starter_token"], data["retirement_digest"])
            if scope is None:
                return self.send(409, "Current managed Starter retirement could not be verified.")
            self.server.active_starter_retirement_challenge = (
                data["nonce"], hashlib.sha256(token.encode("ascii")).digest(), time.monotonic() + 15.0, scope
            )
            payload = {"nonce": data["nonce"], "origin": self.server.origin, "private_serve": True, "intent": "retire-active"}
        elif self.path == "/device/starter/retire-active":
            if (set(data) != {"confirm_retire_active", "private_nonce", "retirement_digest", "starter_token"}
                    or data["confirm_retire_active"] is not True
                    or not isinstance(data.get("private_nonce"), str) or not re.fullmatch(r"[a-f0-9]{64}", data["private_nonce"])
                    or not isinstance(data.get("retirement_digest"), str) or not re.fullmatch(r"[a-f0-9]{64}", data["retirement_digest"])
                    or not isinstance(data.get("starter_token"), str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", data["starter_token"])):
                raise ValueError("Invalid active Starter retirement confirmation.")
            if not self.private_starter_origin():
                return self.send(403, "Owner-only private route verification is unavailable.")
            check = getattr(self.server, "active_starter_retirement_challenge", None)
            if (not check or not hmac.compare_digest(data["private_nonce"], check[0]) or time.monotonic() >= check[2]
                    or not hmac.compare_digest(hashlib.sha256(token.encode("ascii")).digest(), check[1])
                    or not hmac.compare_digest(data["retirement_digest"], check[3][3])):
                return self.send(409, "Starter retirement approval is invalid or expired.")
            self.server.active_starter_retirement_challenge = None
            if not self.local_starter_route_verified():
                return self.send(409, "Private Serve verification is unavailable.")
            result = remote.retire_active_managed_starter(data["starter_token"], data["retirement_digest"], check[3])
            if result == "busy":
                return self.send(409, "Starter activity has not expired. Retry local retirement explicitly.")
            if result not in ("retired", "already_retired"):
                return self.send(409, "Current managed Starter retirement could not be verified.")
            payload = {"retired": True, "already_retired": result == "already_retired"}
        elif self.path == "/device/starter/serve-check":
            fields = set(data)
            managed_enroll = "intent" not in data
            if (fields not in ({"nonce"}, {"nonce", "intent"}) or
                    not isinstance(data.get("nonce"), str) or not re.fullmatch(r"[a-f0-9]{64}", data["nonce"]) or
                    ("intent" in data and data["intent"] != "retire-unclaimed")):
                if managed_enroll:
                    return self.reject_authenticated_starter_enrollment("challenge_shape")
                raise ValueError("Invalid Starter verification nonce or intent.")
            if not self.private_starter_origin():
                if managed_enroll:
                    return self.reject_authenticated_starter_enrollment("challenge_owner_route")
                return self.send(403, "Owner-only private route verification is unavailable.")
            if not self.local_starter_route_verified():
                if managed_enroll:
                    return self.reject_authenticated_starter_enrollment("challenge_topology")
                return self.send(409, "Private Serve verification is unavailable.")
            # Fixed purpose, current paired bearer, exact Serve origin and
            # owner identity are all required. The witness is volatile.
            intent = data.get("intent", "enroll")
            self.server.managed_starter_serve_challenge = (
                data["nonce"], hashlib.sha256(token.encode("ascii")).digest(), time.monotonic() + 15.0, intent
            )
            payload = {"nonce": data["nonce"], "origin": self.server.origin, "private_serve": True}
            if intent != "enroll":
                payload["intent"] = intent
        elif (self.path == "/device/starter/enroll" and "private_nonce" in data
              and (set(data) != {"opt_in", "private_nonce"} or data.get("opt_in") is not True)):
            return self.reject_authenticated_starter_enrollment("commit_shape")
        elif ((self.path == "/device/starter/enroll" and set(data) == {"opt_in", "private_nonce"} and data["opt_in"] is True)
              or (self.path == "/device/starter/retire-unclaimed" and set(data) == {"confirm_retire_unclaimed", "private_nonce"}
                  and data["confirm_retire_unclaimed"] is True)):
            intent = "enroll" if self.path.endswith("/enroll") else "retire-unclaimed"
            nonce = data["private_nonce"]
            check = getattr(self.server, "managed_starter_serve_challenge", None)
            if not self.private_starter_origin():
                if intent == "enroll":
                    return self.reject_authenticated_starter_enrollment("commit_owner_route")
                return self.send(403, "Owner-only private route verification is unavailable.")
            if (not check or check[3] != intent or not isinstance(nonce, str) or not re.fullmatch(r"[a-f0-9]{64}", nonce)
                    or not hmac.compare_digest(nonce, check[0]) or time.monotonic() >= check[2]
                    or not hmac.compare_digest(hashlib.sha256(token.encode("ascii")).digest(), check[1])):
                if intent == "enroll":
                    return self.reject_authenticated_starter_enrollment("commit_approval")
                return self.send(409, "Starter private route approval is invalid or expired.")
            self.server.managed_starter_serve_challenge = None
            if not self.local_starter_route_verified():
                if intent == "enroll":
                    return self.reject_authenticated_starter_enrollment("commit_topology")
                return self.send(409, "Private Serve verification is unavailable.")
            if intent == "retire-unclaimed":
                if not remote.retire_unclaimed_managed_starter():
                    return self.send(409, "There is no unused managed Starter registration to retire.")
                payload = {"retired": True}
            else:
                scoped = remote.enroll_starter(managed=True)
                if scoped is None:
                    return self.reject_authenticated_starter_enrollment("commit_registration")
                payload = {"token": scoped}
        elif self.path == "/device/starter/enroll" and set(data) == {"opt_in"} and data["opt_in"] is True:
            scoped = remote.enroll_starter()
            if scoped is None:
                return self.send(409, "An existing managed Starter cannot be replaced by legacy enrollment.")
            payload = {"token": scoped}
        elif self.path == "/device/starter/poll" and set(data) == {"ready"} and type(data["ready"]) is bool:
            versions = self.headers.get_all("X-Cafe-Starter-Version", [])
            version = versions[0] if len(versions) == 1 and CENTER_VERSION.fullmatch(versions[0]) else None
            payload = {"start": remote.starter_poll(data["ready"], version)}
        elif self.path == "/device/starter/revoke" and not data:
            remote.revoke_starter()
            payload = {"ok": True}
        elif self.path in ("/device/poll", "/device/v2/poll"):
            v2 = self.path == "/device/v2/poll"
            names = V2_ACTIONS if v2 else ACTIONS
            center = data.get("center") if v2 else None
            if v2:
                rejected = device_v2_poll_rejection(data)
                if rejected:
                    return self.reject_authenticated_v2_poll(rejected)
            elif (set(data) != {"ready", "allowed"}
                    or type(data["ready"]) is not bool
                    or not isinstance(data["allowed"], list) or len(data["allowed"]) > len(names)
                    or not all(isinstance(a, str) and a in names for a in data["allowed"])):
                raise ValueError("Invalid device poll.")
            hints = self.headers.get_all("X-Cafe-Play-Blocker", [])
            hint = hints[0] if v2 and len(hints) == 1 and hints[0] in PLAY_HINTS else None
            try:
                payload = {"job": remote.poll(data["ready"], data["allowed"], v2=v2,
                                             about=agent_about_headers(self.headers), play_hint=hint, center=center)}
            except (ValueError, TimeoutError):
                if v2:
                    return self.reject_authenticated_v2_poll("poll_processing")
                raise
            if v2:
                if center is not None or self.headers.get_all("X-Cafe-Control-Center", []) == ["1"]:
                    payload["control_center_v1"] = True
                payload["session_controls_v1"] = True
                payload["shutdown_v1"] = True
                if payload["job"] is not None:
                    payload["timing_v1"] = True
            last_wake = remote.last_wake()
            if last_wake is not None:
                payload["last_wake"] = last_wake
        elif self.path == "/device/v2/do-all-progress":
            if (set(data) not in ({"id", "stage"}, {"id", "stage", "detail"})
                    or not isinstance(data["id"], str)
                    or ("detail" in data and not isinstance(data["detail"], str))):
                raise ValueError("Invalid Do All progress.")
            payload = {"stop": remote.do_all_progress(data["id"], data["stage"], data.get("detail")),
                       "do_all_reason_v1": True, "do_all_detail_v1": True, "do_all_outcomes_v1": True}
        elif self.path in ("/device/result", "/device/v2/result"):
            v2 = self.path == "/device/v2/result"
            keys = set(data)
            allowed = {"id", "result", "reason", "steps", "timing"} if v2 else {"id", "result"}
            if (not {"id", "result"} <= keys <= allowed
                    or not all(isinstance(data[k], str) for k in keys - {"timing"})):
                raise ValueError("Invalid device result.")
            timing = data.get("timing")
            if "timing" in keys and (not isinstance(timing, dict)
                    or set(timing) != {"preflight_ms", "worker_ms"}
                    or any(type(value) is not int or not 0 <= value <= 600000 for value in timing.values())):
                raise ValueError("Invalid device result timing.")
            remote.result(data["id"], data["result"], v2=v2, reason=data.get("reason"),
                          steps=data.get("steps"), timing=timing)
            payload = {"ok": True}
        elif self.path == "/device/revoke" and not data:
            remote.revoke()
            payload = {"ok": True}
        else:
            raise ValueError("Unknown device request.")
        self.send(200, json.dumps(payload), "application/json")

    def do_POST(self):
        if self.path.startswith("/notifications/"):
            return self.notifications_post()
        if self.path == "/device/starter/registration-evidence":
            return self.send(405, "GET required.", headers=(("Allow", "GET"),))
        if self.path.startswith("/admin/profiles/"):
            return self.profile_admin_post()
        if self.path.startswith("/device/"):
            try:
                self.device_request()
            except (ValueError, TimeoutError):
                self.send(400, "Invalid or expired device request.")
            return
        if not self.owner() or self.headers.get_all("Origin", []) != [self.server.origin]:
            self.send(403, "Owner access and same-origin request required.")
            return
        route = self.path
        if route not in ("/pair", "/revoke", "/wake", "/action", "/play-action", "/session-action", "/do-all-stop", "/preferences", "/start-agent", "/center-action", "/retire-legacy-starter"):
            return self.send(404, "Not found.")
        view = "settings" if route in ("/pair", "/revoke", "/preferences") else "play" if route in ("/play-action", "/session-action") else "center" if route in ("/center-action", "/retire-legacy-starter") else "home"
        inline = (route in ("/action", "/play-action", "/session-action", "/wake", "/do-all-stop")
                  and self.headers.get("Accept") == "application/json")

        def finish(destination, **payload):
            if inline:
                return self.send(200, json.dumps({"ok": True, **payload}), "application/json")
            return self.redirect(destination)

        try:
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                raise ValueError("Invalid form.")
            max_fields = 5 if route == "/preferences" else 3 if route in ("/play-action", "/session-action", "/center-action", "/retire-legacy-starter") else 2
            data = parse_qs(self.read_body(), keep_blank_values=True, max_num_fields=max_fields, strict_parsing=True)
            remote = self.server.remote
            if route == "/preferences":
                if set(data) != {"id", "profile", "pin1", "pin2", "pin3"} or any(len(v) != 1 for v in data.values()):
                    raise ValueError("Invalid shortcuts form.")
                remote.once(data["id"][0])
                remote.save_preferences(data["profile"][0] or None,
                                        [data[k][0] for k in ("pin1", "pin2", "pin3") if data[k][0]])
                return self.redirect("/?view=settings#quick-controls")
            if route == "/retire-legacy-starter":
                if not self.private_starter_origin():
                    return self.send(403, "Owner-only private route required.")
                if (set(data) != {"id", "scope", "confirm"} or any(len(v) != 1 for v in data.values())
                        or data["confirm"] != ["remove-legacy-starter"]):
                    raise ValueError("Invalid legacy Starter removal confirmation.")
                remote.retire_legacy_starter(data["id"][0], data["scope"][0])
                return self.redirect("/?view=center")
            expected = {"action", "id"}
            if route == "/center-action":
                expected.add("scope")
            if route == "/play-action" and data.get("action") != ["rdyrepeek"]:
                expected.add("profile")
            if route == "/session-action" and data.get("action") == ["end-cs2"]:
                expected.add("close_id")
            if route == "/session-action" and data.get("action") == ["shutdown-pc"]:
                expected.add("confirm")
            if set(data) != expected or any(len(v) != 1 for v in data.values()):
                raise ValueError("Invalid form.")
            action, request_id = data["action"][0], data["id"][0]
            if route == "/center-action":
                if action == "start-agent":
                    remote.request_starter(center_scope=data["scope"][0], job_id=request_id)
                else:
                    remote.queue_center(action, request_id, data["scope"][0])
                return finish("/?view=center")
            if route == "/play-action":
                remote.queue_play(action, request_id, data["profile"][0] if "profile" in data else None)
                return finish("/?view=activity")
            if route == "/session-action":
                remote.queue_session(action, request_id, data["close_id"][0] if "close_id" in data else None,
                                     confirmation=data["confirm"][0] if "confirm" in data else None)
                return finish("/?view=play#session-shutdown-control" if action == "shutdown-pc"
                              else "/?view=play#session-close-control")
            if route == "/do-all-stop":
                if action:
                    raise ValueError("Invalid stop action.")
                remote.stop_do_all(request_id)
                return finish("/?view=activity")
            if route != "/action":
                if action:
                    raise ValueError("Invalid form action.")
                if route != "/wake":
                    remote.once(request_id)
            if route == "/pair":
                self.page("Copy this one-time pairing secret now. Any old pairing has been revoked.",
                          remote.pair(), view="settings")
            elif route == "/revoke":
                remote.revoke()
                self.redirect("/?view=settings")
            elif route == "/wake":
                remote.mark_wake(request_id)
                finish("/", receipt=f'wake:{remote.last_wake()["at"]}')
            elif route == "/start-agent":
                remote.request_starter()
                finish("/")
            elif route == "/action":
                remote.queue(action, request_id)
                finish("/?view=activity")
        except UpdatingDashboard as exc:
            if inline:
                return self.send(503, json.dumps({"ok": False, "error": str(exc)}), "application/json")
            self.page(str(exc), status=503, view=view)
        except (ValueError, OSError) as exc:
            status = 400 if isinstance(exc, ValueError) else 502
            error = (str(exc) if status == 400 else
                     "Power-on could not be sent. Check the ProDesk network configuration.")
            if inline:
                return self.send(status, json.dumps({"ok": False, "error": error}), "application/json")
            self.page(error, status=status, view=view)


def main():
    os.umask(0o077)
    origin = os.environ["CAFE_HOME_ORIGIN"]
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".ts.net")
            or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
            or parsed.netloc != (parsed.hostname + (f":{parsed.port}" if parsed.port else ""))
            or (parsed.port is not None and not 1 <= parsed.port <= 65535)):
        raise ValueError("Set the exact HTTPS Tailscale Serve origin, without a trailing slash.")
    owner = os.environ["CAFE_HOME_OWNER"].strip()
    if not owner or len(owner) > 254:
        raise ValueError("Set the owner's Tailscale login.")
    mac_text = re.sub(r"[:-]", "", os.environ["CAFE_HOME_MAC"])
    if not re.fullmatch(r"[0-9a-fA-F]{12}", mac_text):
        raise ValueError("Set the wired Windows PC MAC address.")
    mac = bytes.fromhex(mac_text)
    if not any(mac) or mac[0] & 1:
        raise ValueError("The target must be a unicast MAC address.")
    broadcast = str(ipaddress.IPv4Address(os.environ["CAFE_HOME_BROADCAST"]))
    db = Path(os.environ.get("CAFE_HOME_DB", "cafe-home.sqlite3"))
    port = int(os.environ.get("CAFE_HOME_PORT", "8765"))
    peer = parse_probe_peer(os.environ.get("CAFE_HOME_WINDOWS_TAILSCALE_IP"))
    confirmation = WakeConfirmation(peer) if peer is not None else None
    with HomeHTTPServer(("127.0.0.1", port), Handler) as server:
        server.owner, server.origin = owner, origin
        server.profile_admin = None
        server.profile_admin_link = ""
        link = os.environ.get("CAFE_PROFILE_ADMIN_LINK_ORIGIN", "")
        if link:
            try:
                if os.environ.get("CAFE_PROFILE_ADMIN_ENABLED") == "1":
                    raise ValueError("Conflicting local and dedicated Profile Admin")
                server.profile_admin_link = profile_admin_dedicated_origin(link, origin)
            except ValueError:
                logging.warning("Dedicated Profile Admin link unavailable; Home Remote remains enabled.")
        elif os.environ.get("CAFE_PROFILE_ADMIN_ENABLED") == "1":
            try:
                server.profile_admin = ProfileAdmin(os.environ["CAFE_PROFILE_ADMIN_PUBLIC_ORIGIN"], int(os.environ["CAFE_PROFILE_ADMIN_PEER_UID"]))
                if server.profile_admin.public_origin == origin:
                    raise ValueError("Public and private origins must differ")
            except (ValueError, KeyError):
                server.profile_admin = None
                logging.warning("Profile Admin configuration unavailable; Home Remote remains enabled.")
        state = Path.home() / ".local/state/cafe-home-remote/deploy"
        server.deployment_info = DeploymentInfo(__file__, state)
        server.notification_topology = (os.environ.get("CAFE_HOME_NOTIFICATIONS_ENABLED") == "1" and
                                        verify_private_starter_serve(origin, port))
        if server.notification_topology:
            notification_store, server.notification_public_key = load_notification_store()
        else:
            notification_store, server.notification_public_key = None, None
        server.remote = Remote(db, lambda: send_wake(mac, broadcast), confirmation=confirmation,
                               notification_store=notification_store)
        server.serve_forever()


if __name__ == "__main__":
    main()
