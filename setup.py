import io

from setuptools import setup

with io.open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name='Maat',
    author='Melvin Bijman',
    author_email='bijman.m.m@gmail.com',
    version='3.1.0',
    license='MIT',

    packages=['maat', 'maat.adaptors'],
    package_data={'maat': ['py.typed']},

    platforms=['any'],

    description='Zero-dependency pure-Python validation and transformation engine for dictionaries, plain classes, and dataclasses',
    long_description=long_description,
    long_description_content_type='text/markdown',

    url='https://github.com/Attumm/Maat',
    python_requires='>=3.8',

    classifiers=[
        'Development Status :: 5 - Production/Stable',
        'Intended Audience :: Developers',
        'Operating System :: OS Independent',

        'License :: OSI Approved :: MIT License',

        'Programming Language :: Python :: 3',
        'Programming Language :: Python :: 3.8',
        'Programming Language :: Python :: 3.9',
        'Programming Language :: Python :: 3.10',
        'Programming Language :: Python :: 3.11',
        'Programming Language :: Python :: 3.12',
        'Programming Language :: Python :: 3.13',
    ],
)
