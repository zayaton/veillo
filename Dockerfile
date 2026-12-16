# One image for the whole application: Spark master, Spark worker, the website and the pipeline worker.
# Why a single image? PySpark runs our Python functions (NLP) ON THE SPARK WORKERS. The workers therefore
# need exactly the same Python, the same libraries and the same spaCy models as the driver.
FROM apache/spark:3.5.3-java17-python3

USER root

# System libraries needed by WeasyPrint (HTML -> PDF) and fonts for the PDF report
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3-pip libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b \
        fonts-dejavu-core curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip3 install --no-cache-dir -r requirements.txt \
 && pip3 install --no-cache-dir \
    https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.7.1/en_core_web_sm-3.7.1-py3-none-any.whl \
    https://github.com/explosion/spacy-models/releases/download/fr_core_news_md-3.7.0/fr_core_news_md-3.7.0-py3-none-any.whl

# Headless Chromium (Playwright) for the websites built with JavaScript, with its system libraries
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright
RUN python3 -m playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

# Scrapling's browsers (stealth browser for protected sites such as Cloudflare) and their libraries
RUN scrapling install && rm -rf /var/lib/apt/lists/*

# NLTK resources (English tokenizer, stop words, POS tagger, WordNet lemmatizer)
ENV NLTK_DATA=/usr/share/nltk_data
RUN python3 -m nltk.downloader -d /usr/share/nltk_data \
    punkt punkt_tab stopwords wordnet omw-1.4 averaged_perceptron_tagger averaged_perceptron_tagger_eng

ENV PYTHONPATH=/app:/opt/spark/python/lib/pyspark.zip:/opt/spark/python/lib/py4j-0.10.9.7-src.zip \
    PYSPARK_PYTHON=python3 \
    PYSPARK_DRIVER_PYTHON=python3 \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib

COPY . /app
