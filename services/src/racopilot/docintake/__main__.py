from .run import main

# 台帳を並列に入れるプロセス(spawn)は、このモジュールを読み直す。そのときに取り込みをもう一度始めないよう守る
if __name__ == "__main__":
    main()
