from setuptools import setup, find_packages

with open("requirements.txt") as f:
    install_requires = f.read().strip().split("\n")

# get version from __version__ variable in dagaar_data_archive/__init__.py
from dagaar_data_archive import __version__ as version

setup(
    name="dagaar_data_archive",
    version=version,
    description="Production-grade long-term data archive for ERPNext",
    author="Dagaar Technology",
    author_email="info@dagaartech.com",
    packages=find_packages(),
    zip_safe=False,
    include_package_data=True,
    install_requires=install_requires,
)
