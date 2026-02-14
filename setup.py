from setuptools import setup, find_packages

setup(
    name="arctic-policy-engine",
    version="5.0.0",
    description="Arctic Policy Intelligence Engine — 15-Layer Production Pipeline",
    long_description=open("README.md").read() if __import__("os").path.exists("README.md") else "",
    long_description_content_type="text/markdown",
    author="Your Name",
    author_email="your.email@university.edu",
    url="https://github.com/yourusername/arctic-policy-engine",
    license="MIT",
    
    package_dir={"": "src"},
    packages=find_packages(where="src"),
    
    python_requires=">=3.10",
    
    install_requires=[
        "openai>=1.0.0",
        "pdfplumber>=0.9.0",
        "beautifulsoup4>=4.12.0",
        "python-docx>=0.8.11",
        "numpy>=1.24.0",
        "pyserini>=0.25.0",
        "httpx>=0.27.0",
    ],
    
    extras_require={
        "api": [
            "fastapi>=0.100.0",
            "uvicorn[standard]>=0.23.0",
        ],
        "indexing": [
            "faiss-cpu>=1.7.4",
        ],
        "anthropic": [
            "anthropic>=0.18.0",
        ],
        "dev": [
            "pytest>=7.0.0",
            "pytest-cov>=4.0.0",
            "black>=23.0.0",
            "ruff>=0.1.0",
        ],
        "all": [
            "fastapi>=0.100.0",
            "uvicorn[standard]>=0.23.0",
            "faiss-cpu>=1.7.4",
            "anthropic>=0.18.0",
            "pytest>=7.0.0",
        ],
    },
    
    entry_points={
        "console_scripts": [
            "arctic-engine=pipeline.arctic_pipeline:main",
        ],
    },
    
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Education",
        "Intended Audience :: Science/Research",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Scientific/Engineering :: Artificial Intelligence",
        "Topic :: Security",
    ],
)
