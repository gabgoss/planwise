# The Linux test image of `python -B tools/suite.py --linux`: the CI job "Tests (ubuntu-...)" on a
# developer machine. suite.py builds it and passes every version as a build argument, read from
# the files CI reads: .python-version, .node-version and tools/requirements-test.txt. The base image
# is the CI runner label in .github/workflows/ci.yml. tests/test_ci_versions.py fails when the two
# differ. No version is written here.
ARG UBUNTU
FROM ubuntu:${UBUNTU}

ARG UBUNTU
ARG PYTHON_VERSION
ARG NODE_VERSION

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 PYTHONDONTWRITEBYTECODE=1
# git comes from the git-core PPA, as on the GitHub runner image, not from Ubuntu's own older package.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl xz-utils jq software-properties-common gpg-agent \
 && add-apt-repository -y ppa:git-core/ppa \
 && apt-get install -y --no-install-recommends git \
 && apt-get purge -y software-properties-common gpg-agent && apt-get autoremove -y \
 && rm -rf /var/lib/apt/lists/*

# The CPython build that actions/setup-python installs on the runner, found in its manifest.
RUN url=$(curl -fsSL https://raw.githubusercontent.com/actions/python-versions/main/versions-manifest.json \
      | jq -r --arg v "$PYTHON_VERSION" --arg u "$UBUNTU" \
        '.[] | select(.version == $v) | .files[] | select(.platform == "linux" and .platform_version == $u and .arch == "x64") | .download_url') \
 && test -n "$url" \
 && mkdir -p /tmp/py /opt/hostedtoolcache \
 && curl -fsSL "$url" | tar -xz -C /tmp/py \
 && cd /tmp/py && RUNNER_TOOL_CACHE=/opt/hostedtoolcache AGENT_TOOLSDIRECTORY=/opt/hostedtoolcache bash ./setup.sh \
 && rm -rf /tmp/py
ENV PATH=/opt/hostedtoolcache/Python/${PYTHON_VERSION}/x64/bin:${PATH}

RUN curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" | tar -xJ -C /opt \
 && ln -s /opt/node-v${NODE_VERSION}-linux-x64/bin/node /usr/local/bin/node

COPY requirements-test.txt /tmp/requirements-test.txt
RUN python -m pip install --no-cache-dir -r /tmp/requirements-test.txt && rm /tmp/requirements-test.txt

# The GitHub runner's user is "runner", uid 1001. root ignores file modes, so the suite runs as this user.
RUN useradd -m -u 1001 runner
USER runner
WORKDIR /home/runner
