CREATE SECRET lake (
    TYPE s3,
    scope 's3://lake',
    use_ssl false,
    key_id 'koan',
    secret 'koansecret',
    url_style 'path',
    endpoint 's3:9000',
    region 'us-east-1'
);
