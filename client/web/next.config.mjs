const network = process.env.ALKEN_NETWORK_ORIGIN || 'https://alken.144-91-113-54.sslip.io';

export default {
  ...(process.env.ALKEN_STANDALONE === '1' && { output: 'standalone' }),
  devIndicators: false,
  env: { ALKEN_NETWORK_ORIGIN: network },
  transpilePackages: ['@alken/ui'],
  async headers() {
    return [
      {
        source: '/coverage/earth.json',
        headers: [{ key: 'Cache-Control', value: 'public, max-age=86400' }],
      },
    ];
  },
  async rewrites() {
    return [{ source: '/network/status.json', destination: network + '/status.json' }];
  },
  async redirects() {
    return [
      { source: '/network', destination: '/network/index.html', permanent: false },
      { source: '/leaderboard', destination: '/network/index.html#leaderboard', permanent: false },
    ];
  },
};
