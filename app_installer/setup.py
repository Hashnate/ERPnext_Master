from setuptools import setup, find_packages

with open("requirements.txt") as f:
	install_requires = f.read().strip().split("\n")

from app_installer import __version__ as version

setup(
	name="app_installer",
	version=version,
	description="Simple ERPNext App Installer for allowlisted GitHub repositories",
	author="Hashnate",
	author_email="sivathees@hashnate.com",
	packages=find_packages(),
	zip_safe=False,
	include_package_data=True,
	install_requires=[r for r in install_requires if r and not r.startswith("#")],
)
