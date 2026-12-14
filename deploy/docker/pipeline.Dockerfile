# Flink のジョブ1つを application mode で動かすイメージ。JOB=intake か checks。
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /src
COPY pipeline/ ./
RUN mvn -q -DskipTests package

FROM flink:2.3.1-java17
ARG JOB
COPY --from=build /src/${JOB}/target/${JOB}-0.1.0-job.jar /opt/flink/usrlib/job.jar
# チェックポイントのストレージ。空の名前付きボリュームは、この所有者を引き継ぐ(root のままだと flink が書けない)。
USER root
RUN mkdir -p /checkpoints && chown flink:flink /checkpoints
USER flink
